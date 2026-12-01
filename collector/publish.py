"""실행별 원본을 보관하고 같은 공연의 유효한 관측을 자료 기준시각별로 병합한다."""
import csv
import os
import shutil
import subprocess
import tempfile
from pathlib import Path


def merge_observations(directory: Path, label: str) -> int:
    output = directory / f"{label}.csv"
    files = sorted((directory / "segments" / label).glob("*.csv"))
    if output.exists():
        files.insert(0, output)  # 기존 팀·외부 관측도 유지한다.
    rows = {}
    fields = []
    for path in files:
        with path.open(encoding="utf-8-sig", newline="") as f:
            reader = csv.DictReader(f)
            fields.extend(k for k in reader.fieldnames or [] if k not in fields)
            for row in reader:
                stamp = row.get("ppltn_time", "").replace("T", " ")[:16]
                if not stamp or row.get("status") != "ok" or not row.get("ppltn_min") or not row.get("ppltn_max"):
                    continue
                received = row.get("fetched_at_kst", "").replace("T", " ")[:19]
                if stamp not in rows or received > rows[stamp][0]:
                    rows[stamp] = (received, row)
    if rows:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", newline="", dir=directory, delete=False) as tmp:
            writer = csv.DictWriter(tmp, fieldnames=fields)
            writer.writeheader()
            writer.writerows(rows[stamp][1] for stamp in sorted(rows))
        os.replace(tmp.name, output)
    return len(rows)


def publish(root: Path, directory: Path, label: str, paths: list[Path]) -> None:
    """매번 최신 반영 브랜치(기본 main, PUBLISH_BRANCH로 바꿈)에서 두 파일과 집계만 커밋한다. 동시 푸시가 앞서면 다시 병합한다."""
    branch = os.environ.get("PUBLISH_BRANCH") or "main"
    relative_dir = directory.relative_to(root)
    files = [p.relative_to(directory) for p in paths if p.is_file()]
    if not files:
        return

    def git(cwd, *args, check=True):
        return subprocess.run(["git", *args], cwd=cwd, check=check, capture_output=True)

    for _ in range(3):
        git(root, "fetch", "--quiet", "origin", branch)
        with tempfile.TemporaryDirectory() as tmp:
            tree = Path(tmp) / "snapshot"
            git(root, "worktree", "add", "--quiet", "--detach", str(tree), "FETCH_HEAD")
            try:
                dest = tree / relative_dir
                for name in files:
                    (dest / name).parent.mkdir(parents=True, exist_ok=True)
                    shutil.copyfile(directory / name, dest / name)
                merge_observations(dest, label)
                git(tree, "add", "--", str(relative_dir))
                if git(tree, "diff", "--cached", "--quiet", check=False).returncode == 0:
                    return
                git(tree, "commit", "--quiet", "-m", f"수집: {label} 관측 저장")
                if git(tree, "push", "--quiet", "origin", f"HEAD:{branch}", check=False).returncode == 0:
                    return
            finally:
                git(root, "worktree", "remove", "--force", str(tree))
    raise RuntimeError(f"최신 {branch}에 수집 원본을 반영하지 못했습니다.")
