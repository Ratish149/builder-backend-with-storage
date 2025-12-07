import os
import shutil
import stat
import time
from pathlib import Path

import git
from django.conf import settings


class FileService:
    def __init__(self, workspace_id):
        self.workspace_id = workspace_id
        self.base_path = settings.MEDIA_ROOT / "workspaces" / str(workspace_id)

    def _ensure_dir(self):
        self.base_path.mkdir(parents=True, exist_ok=True)

    def _get_safe_path(self, path):
        self._ensure_dir()
        clean_path = str(path).lstrip("/\\")
        full_path = (self.base_path / clean_path).resolve()
        if not str(full_path).startswith(str(self.base_path.resolve())):
            raise PermissionError("Access denied: Path traversal attempt detected.")
        return full_path

    # --- Helper for Windows file deletion ---
    def _force_delete(self, action, name, exc):
        """
        Handler for shutil.rmtree to fix Read-Only files (common in .git)
        on Windows which cause Access Denied errors.
        """
        os.chmod(name, stat.S_IWRITE)
        os.remove(name)

    def _cleanup_workspace(self):
        """Robustly delete the workspace directory."""
        if self.base_path.exists():
            print(f"FileService: Cleaning up {self.base_path}...")
            # Try multiple times
            for i in range(3):
                try:
                    shutil.rmtree(self.base_path, onerror=self._force_delete)
                    break
                except Exception as e:
                    print(f"FileService: Cleanup attempt {i + 1} failed: {e}")
                    time.sleep(0.5)

            # Final check
            if self.base_path.exists():
                print("FileService: CRITICAL - Could not delete workspace.")
                # Try to rename it away if we can't delete it? No, that spills junk.
                # Just raise error to prevent working on dirty state
                raise OSError("Could not clean workspace. File locking issue.")
            else:
                print("FileService: Cleanup successful.")

    def clone_repo(self, repo_url, token=None):
        print(f"FileService: Cloning {repo_url} into {self.base_path}")

        # Ensure clean slate
        try:
            self._cleanup_workspace()
        except OSError:
            # If we really can't delete, we fail the clone.
            raise Exception(
                "Cannot clean up previous workspace. Please wait or restart server."
            )

        final_url = repo_url
        if token and "github.com" in repo_url:
            parts = repo_url.split("://")
            if len(parts) == 2:
                final_url = f"{parts[0]}://{token}@{parts[1]}"

        try:
            git.Repo.clone_from(final_url, self.base_path)
            repo = git.Repo(self.base_path)
            with repo.config_writer() as git_config:
                git_config.set_value("user", "name", "Builder User")
                git_config.set_value("user", "email", "builder@example.com")
            print("FileService: Clone successful")
            return True
        except Exception as e:
            print(f"FileService: Clone failed: {e}")
            raise Exception(f"Clone failed: {str(e)}")

    def push_changes(self, message, token=None):
        print("FileService: Starting push sequence...")
        if not self.base_path.exists():
            print("FileService: Workspace does not exist")
            raise FileNotFoundError("Workspace does not exist.")

        try:
            repo = git.Repo(self.base_path)
            origin = repo.remote(name="origin")

            print("FileService: Git Add...")
            repo.git.add("--all")

            print("FileService: Committing...")
            try:
                repo.git.commit("-m", message or "Update from Builder")
            except git.GitCommandError as e:
                err_str = str(e).lower()
                if "nothing to commit" in err_str or "clean" in err_str:
                    print("FileService: Nothing to commit.")
                else:
                    raise e

            print("FileService: Pushing to origin...")
            origin.push()
            print("FileService: Push successful.")

            # Cleanup
            del repo
            del origin
            import gc

            gc.collect()

            self._cleanup_workspace()

            return True
        except Exception as e:
            print(f"FileService: Push failed: {e}")
            raise Exception(f"Push failed: {str(e)}")

    def read_file(self, path):
        full_path = self._get_safe_path(path)
        if not full_path.exists() or not full_path.is_file():
            raise FileNotFoundError(f"File not found: {path}")
        with open(full_path, "r", encoding="utf-8") as f:
            return f.read()

    def write_file(self, path, content):
        full_path = self._get_safe_path(path)
        full_path.parent.mkdir(parents=True, exist_ok=True)
        with open(full_path, "w", encoding="utf-8") as f:
            f.write(content)
        return True

    def generate_tree(self):
        if not self.base_path.exists():
            return {"action": "tree", "items": []}

        IGNORED_DIRS = {
            ".git",
            "node_modules",
            "__pycache__",
            ".next",
            "venv",
            ".venv",
            "dist",
            "build",
            ".idea",
            ".vscode",
        }

        def build_tree(directory):
            items = []
            try:
                entries = sorted(
                    os.scandir(directory),
                    key=lambda e: (not e.is_dir(), e.name.lower()),
                )
                for entry in entries:
                    if entry.name in IGNORED_DIRS:
                        continue
                    rel_path = str(
                        Path(entry.path).relative_to(self.base_path)
                    ).replace("\\", "/")
                    item = {"name": entry.name, "path": rel_path}
                    if entry.is_dir():
                        item["type"] = "folder"
                        item["children"] = build_tree(entry.path)
                    else:
                        item["type"] = "file"
                    items.append(item)
            except OSError:
                pass
            return items

        return {"action": "tree", "items": build_tree(self.base_path)}
