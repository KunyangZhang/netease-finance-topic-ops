"""Codex 调用层：子进程执行 `codex exec <prompt>`，全局单任务 + 队列 + 失败重试 + 日志落盘。

同一时刻只允许一个任务运行（选题流程会写台账库，避免并发写冲突）；
其余任务排队，页面可见排队状态。
"""
import glob
import hashlib
import json
import os
import queue
import shlex
import subprocess
import threading
import uuid

from . import config, db


class JobManager:
    def __init__(self):
        self._q = queue.Queue()
        self._proc = None
        self._proc_job_id = None
        self._lock = threading.Lock()
        self._worker = threading.Thread(target=self._loop, daemon=True)
        self._worker.start()

    # ---------- 对外接口 ----------

    def submit(self, job_type: str, biz_date: str, prompt_text: str,
               user_instruction: str = "", topic_ids=None,
               retried: int = 0, job_id: str = None) -> dict:
        job_id = job_id or (config.now().strftime("%Y%m%d") + "-" + uuid.uuid4().hex[:8])
        db.insert_job({
            "job_id": job_id,
            "job_type": job_type,
            "biz_date": biz_date,
            "status": "queued",
            "prompt_text": prompt_text,
            "user_instruction": user_instruction,
            "topic_ids_json": json.dumps(topic_ids or [], ensure_ascii=False),
            "retried": retried,
            "created_at": config.now_iso(),
        })
        self._q.put(job_id)
        return db.get_job(job_id)

    def cancel(self, job_id: str) -> bool:
        job = db.get_job(job_id)
        if not job:
            return False
        if job["status"] == "queued":
            db.update_job(job_id, status="cancelled", finished_at=config.now_iso(),
                          error_text="排队中被取消")
            return True
        if job["status"] == "running":
            with self._lock:
                proc = self._proc if self._proc_job_id == job_id else None
            if proc and proc.poll() is None:
                proc.terminate()
            db.update_job(job_id, status="cancelled", finished_at=config.now_iso(),
                          error_text="运行中被取消")
            return True
        return False

    def status(self) -> dict:
        return {"running": db.running_job(), "queued": db.queued_count()}

    # ---------- 内部执行 ----------

    @staticmethod
    def _wait_for_process(proc, timeout_sec):
        timeout = int(timeout_sec or 0)
        return proc.wait(timeout=timeout) if timeout > 0 else proc.wait()

    @staticmethod
    def _runtime_env() -> dict:
        """Normalize the sparse systemd environment for CLI subprocesses."""
        env = os.environ.copy()
        home = os.path.expanduser("~")
        env.setdefault("HOME", home)
        env.setdefault("USER", "root")
        env.setdefault("LOGNAME", env["USER"])
        env.setdefault("SHELL", "/bin/bash")
        required_bins = [
            os.path.join(home, ".tencent-news-cli", "bin"),
            os.path.join(home, ".local", "bin"),
        ]
        env["PATH"] = os.pathsep.join([*required_bins, env.get("PATH", "")])
        return env

    def _loop(self):
        while True:
            job_id = self._q.get()
            job = db.get_job(job_id)
            if not job or job["status"] != "queued":
                continue
            try:
                self._execute(job)
            except Exception as exc:  # 兜底，不让 worker 线程死掉
                db.update_job(job_id, status="failed",
                              error_text=f"runner 异常: {exc}"[:2000],
                              finished_at=config.now_iso())

    def _execute(self, job: dict):
        cfg = config.get()
        job_id = job["job_id"]
        log_path = os.path.join(config.logs_dir(), f"{job_id}.log")

        preflight = config.preflight_command()
        if preflight:
            try:
                check = subprocess.run(
                    preflight, cwd=config.repo_path(), capture_output=True, text=True,
                    encoding="utf-8", errors="replace", timeout=240, check=False,
                    env=self._runtime_env())
            except (OSError, subprocess.TimeoutExpired) as exc:
                db.update_job(job_id, status="failed", exit_code=126,
                              error_text=f"运行环境预检失败：{exc}"[:2000],
                              finished_at=config.now_iso())
                return
            if check.returncode != 0:
                detail = (check.stdout + "\n" + check.stderr).strip()
                db.update_job(
                    job_id, status="failed", exit_code=126,
                    error_text=("运行环境预检未通过，任务未启动。" +
                                (f" 详情：{detail[-1500:]}" if detail else ""))[:2000],
                    finished_at=config.now_iso())
                return
        cmd = shlex.split(cfg["codex"]["command"]) + list(cfg["codex"]["extra_args"] or [])
        cmd.append(job["prompt_text"])
        shown_cmd = " ".join(cmd[:-1]) + " <prompt>"

        db.update_job(job_id, status="running", started_at=config.now_iso(),
                      command=shown_cmd, log_path=log_path)
        editorial_snapshot = (
            self._snapshot_editorial_redo(job)
            if job["job_type"] == "redo_editorial" else None
        )

        timed_out = False
        with open(log_path, "w", encoding="utf-8") as logf:
            logf.write(f"# job {job_id} ({job['job_type']}) biz_date={job['biz_date']}\n")
            logf.write(f"$ {shown_cmd}\n")
            logf.write("# ---- prompt ----\n" + job["prompt_text"] + "\n# ---- output ----\n")
            logf.flush()
            try:
                proc = subprocess.Popen(
                    cmd, cwd=config.repo_path(),
                    stdout=logf, stderr=subprocess.STDOUT, text=True,
                    env=self._runtime_env())
            except FileNotFoundError as exc:
                db.update_job(job_id, status="failed", exit_code=127,
                              error_text=f"命令不存在: {exc}",
                              finished_at=config.now_iso())
                return
            with self._lock:
                self._proc, self._proc_job_id = proc, job_id
            try:
                rc = self._wait_for_process(proc, cfg["codex"].get("timeout_sec"))
            except subprocess.TimeoutExpired:
                timed_out = True
                proc.kill()
                rc = -9
            finally:
                with self._lock:
                    self._proc, self._proc_job_id = None, None

        # 运行中被取消：以取消为准，不再改状态
        if db.get_job(job_id)["status"] == "cancelled":
            return

        if rc == 0:
            if editorial_snapshot is not None:
                verification_error = self._verify_editorial_redo(job, editorial_snapshot)
                if verification_error:
                    db.update_job(
                        job_id, status="failed", exit_code=0,
                        error_text=f"Codex正常退出，但编辑阶段重做未完成：{verification_error}"[:2000],
                        finished_at=config.now_iso(),
                    )
                    return
            artifacts = self._collect_artifacts(job)
            db.update_job(job_id, status="succeeded", exit_code=rc,
                          artifacts_json=json.dumps(artifacts, ensure_ascii=False),
                          finished_at=config.now_iso())
            return

        error = f"退出码 {rc}" + ("（超时）" if timed_out else "")
        db.update_job(job_id, status="failed", exit_code=rc,
                      error_text=error, finished_at=config.now_iso())

        # 定时/手动任务失败自动重试一次
        if (cfg["codex"].get("retry_once") and job["job_type"] in ("scheduled", "manual")
                and not job["retried"]):
            self.submit(job["job_type"], job["biz_date"], job["prompt_text"],
                        user_instruction=(job["user_instruction"] or "") + "（失败后自动重试）",
                        topic_ids=json.loads(job["topic_ids_json"] or "[]"),
                        retried=1)

    @staticmethod
    def _sha256(path: str) -> str:
        digest = hashlib.sha256()
        with open(path, "rb") as handle:
            for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                digest.update(chunk)
        return digest.hexdigest()

    @classmethod
    def _snapshot_editorial_redo(cls, job: dict) -> dict:
        root = config.outputs_dir(job["biz_date"])
        delivery = os.path.join(root, "delivery")
        upstream = [
            os.path.join(root, "raw-materials.json"),
            os.path.join(root, "deepseek-material-reviews.json"),
            os.path.join(root, "deepseek-review-audit.json"),
        ]
        outputs = [
            os.path.join(delivery, "candidates.json"),
            os.path.join(delivery, "topic-ledger.sqlite"),
            os.path.join(delivery, f"{job['biz_date']}-topic-ledger.xlsx"),
            os.path.join(delivery, f"{job['biz_date']}-finance-topics.docx"),
            os.path.join(root, "index.html"),
        ]
        return {
            "upstream": {
                path: cls._sha256(path) if os.path.isfile(path) else None
                for path in upstream
            },
            "outputs": {
                path: os.stat(path).st_mtime_ns if os.path.isfile(path) else None
                for path in outputs
            },
        }

    @classmethod
    def _verify_editorial_redo(cls, job: dict, before: dict) -> str:
        missing_upstream = [path for path, digest in before["upstream"].items() if digest is None]
        if missing_upstream:
            return "上游复用文件缺失：" + "、".join(os.path.basename(path) for path in missing_upstream)
        changed_upstream = [
            path for path, digest in before["upstream"].items()
            if not os.path.isfile(path) or cls._sha256(path) != digest
        ]
        if changed_upstream:
            return "不应改写的上游文件发生变化：" + "、".join(
                os.path.basename(path) for path in changed_upstream
            )
        stale_outputs = []
        for path, old_mtime in before["outputs"].items():
            if not os.path.isfile(path):
                stale_outputs.append(os.path.basename(path))
                continue
            if old_mtime is not None and os.stat(path).st_mtime_ns <= old_mtime:
                stale_outputs.append(os.path.basename(path))
        if stale_outputs:
            return "以下交付物没有在本任务中更新：" + "、".join(stale_outputs)

        candidates_path = os.path.join(
            config.outputs_dir(job["biz_date"]), "delivery", "candidates.json"
        )
        try:
            with open(candidates_path, "r", encoding="utf-8") as handle:
                topics = json.load(handle).get("topics", [])
        except (OSError, ValueError, AttributeError) as exc:
            return f"candidates.json无法读取：{exc}"
        submitted = [topic for topic in topics if topic.get("status") == "submitted"]
        forbidden = (
            "现有资料能证明事件和直接后果，但仍需拆分形成机制与持续性",
            "官方文件中的程序状态不能提前写成最终结论",
        )
        seen = set()
        for topic in topics:
            contradictions = [
                str(item).strip() for item in topic.get("contradictions", [])
                if str(item).strip()
            ]
            if not contradictions:
                return f"{topic.get('topic_id') or '未知题目'}缺少contradictions"
            for item in contradictions:
                if any(phrase in item for phrase in forbidden):
                    return f"{topic.get('topic_id') or '未知题目'}仍含通用contradictions"
                if item in seen:
                    return f"存在跨题重复contradictions：{item[:80]}"
                seen.add(item)
        return ""

    @staticmethod
    def _collect_artifacts(job: dict) -> dict:
        """任务成功后扫描当天产物目录，记录 Word/Excel/JSON 路径。"""
        def pick(patterns):
            for pat in patterns:
                hits = sorted(glob.glob(pat))
                if hits:
                    return hits[0]
            return None

        out_dir = config.outputs_dir(job["biz_date"])
        if job["job_type"] == "adhoc":
            out_dir = os.path.join(out_dir, "adhoc", job["job_id"])
        elif job["job_type"] == "writing_outline":
            out_dir = os.path.join(out_dir, "outlines", job["job_id"])
        artifacts = {"dir": out_dir if os.path.isdir(out_dir) else None}
        if not artifacts["dir"]:
            return artifacts
        docx = sorted(glob.glob(os.path.join(out_dir, "**", "*.docx"), recursive=True))
        xlsx = sorted(glob.glob(os.path.join(out_dir, "**", "*.xlsx"), recursive=True))
        outline_docx = [p for p in docx if "writing-outlines" in os.path.basename(p).lower()]
        preferred_docx = [p for p in docx if "选题" in p or "topic" in p.lower()]
        artifacts["word"] = (outline_docx or preferred_docx or docx or [None])[0]
        artifacts["excel"] = (xlsx or [None])[0]
        artifacts["json"] = sorted(glob.glob(os.path.join(out_dir, "**", "*.json"), recursive=True))
        artifacts["web"] = os.path.join(out_dir, "index.html") if os.path.isfile(os.path.join(out_dir, "index.html")) else None
        return artifacts
