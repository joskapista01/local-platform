"""Run external commands without a shell."""
import shutil
import subprocess


def run(*args, stdin: str | None = None, check: bool = True, cwd=None, env: dict | None = None) -> str:
    exe = shutil.which(str(args[0]))
    if not exe:
        raise SystemExit(f"{args[0]} is not on PATH")
    done = subprocess.run([exe, *map(str, args[1:])], input=stdin, cwd=cwd, env=env, capture_output=True,
                          text=True, encoding="utf-8", errors="replace")
    if check and done.returncode:
        raise RuntimeError(f"{' '.join(map(str, args))} failed:\n{done.stderr.strip() or done.stdout.strip()}")
    return done.stdout

