import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import git_uncounted as tool

ME = ("Ada", "ada@real.dev")
GITHUB = "https://github.com/ada/engine.git"


class Case(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = os.path.realpath(tmp.name)
        config = os.path.join(self.root, "gitconfig")
        with open(config, "w") as f:
            f.write("[user]\n\tname = Ada\n\temail = ada@real.dev\n[init]\n\tdefaultBranch = main\n[commit]\n\tgpgsign = false\n")
        patch = mock.patch.dict(os.environ, {"GIT_CONFIG_GLOBAL": config, "GIT_CONFIG_NOSYSTEM": "1"})
        patch.start()
        self.addCleanup(patch.stop)
        self.addCleanup(os.chdir, os.getcwd())
        self.clock = 1700000000

    def git(self, repo, *args, **env):
        return subprocess.run(["git", "-C", repo, *args], check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, env={**os.environ, **env}).stdout.decode().strip()

    def repo(self, name="engine", url=GITHUB):
        path = os.path.join(self.root, "code", name)
        os.makedirs(path)
        self.git(path, "init", "-q")
        if url:
            self.git(path, "remote", "add", "origin", url)
        return path

    def commit(self, repo, message, who=ME):
        self.clock += 60
        with open(os.path.join(repo, "file.txt"), "a") as f:
            f.write(message + "\n")
        self.git(repo, "add", ".")
        when = f"{self.clock} +0530"
        self.git(repo, "commit", "-q", "-m", message, GIT_AUTHOR_NAME=who[0], GIT_AUTHOR_EMAIL=who[1], GIT_AUTHOR_DATE=when,
                 GIT_COMMITTER_NAME=who[0], GIT_COMMITTER_EMAIL=who[1], GIT_COMMITTER_DATE=when)
        return self.git(repo, "rev-parse", "HEAD")

    def pushed(self, repo, branch="main", default=True):
        """Stands in for a push: nothing in these tests touches a network."""
        self.git(repo, "update-ref", f"refs/remotes/origin/{branch}", branch)
        if default:
            self.git(repo, "symbolic-ref", "refs/remotes/origin/HEAD", f"refs/remotes/origin/{branch}")

    def run_tool(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = tool.main(list(args))
        return code, out.getvalue(), err.getvalue()

    def look(self, *args):
        code, out, err = self.run_tool(os.path.join(self.root, "code"), "--json", *args)
        self.assertEqual(code, 0, err)
        return {os.path.basename(r["path"]): {p["why"]: p["count"] for p in r["problems"]} for r in json.loads(out)["repositories"]}


class Addresses(unittest.TestCase):
    def test_which_can_be_linked(self):
        for good in ["ada@real.dev", "123+ada@users.noreply.github.com", "a@mail.localhost.com"]:
            self.assertTrue(tool.can_link(good), good)
        for bad in ["ada@localhost", "ada@Adas-MacBook.local", "ada@pc", "", "ada", "@real.dev", "ada@example.com", "ada@router.lan"]:
            self.assertFalse(tool.can_link(bad), bad)


class Looking(Case):
    def test_all_fine(self):
        r = self.repo()
        self.commit(r, "one")
        self.pushed(r)
        self.assertEqual(self.look(), {"engine": {}})

    def test_each_reason(self):
        r = self.repo()
        self.commit(r, "fine")
        self.commit(r, "laptop", ("ada", "ada@Adas-Mac.local"))
        self.commit(r, "old job", ("Ada", "ada@oldjob.com"))
        self.commit(r, "a colleague", ("Bob", "bob@real.dev"))
        self.pushed(r)
        self.git(r, "switch", "-qc", "feature")
        self.commit(r, "on a branch")
        self.pushed(r, "feature", default=False)
        self.commit(r, "local only")
        self.commit(self.repo("notes", url=None), "private")
        self.commit(self.repo("elsewhere", url="https://gitlab.com/ada/x.git"), "gitlab")
        self.assertEqual(self.look(), {
            "engine": {"impossible": 1, "unlinked": 1, "branch": 1, "unpushed": 1}, "notes": {"no-remote": 1}, "elsewhere": {"no-remote": 1}})

    def test_address_case_does_not_matter(self):
        r = self.repo()
        self.commit(r, "one", ("Ada", "Ada@Real.dev"))
        self.pushed(r)
        self.assertEqual(self.look(), {"engine": {}})

    def test_a_second_address_can_be_given(self):
        r = self.repo()
        self.commit(r, "one", ("Ada", "ada@oldjob.com"))
        self.pushed(r)
        self.assertEqual(self.look("--email", ME[1], "--email", "ada@oldjob.com"), {"engine": {}})

    def settings(self, *lines):
        with open(os.environ["GIT_CONFIG_GLOBAL"], "w") as f:
            f.write("\n".join(["[init]", "\tdefaultBranch = main", *lines]) + "\n")

    def test_an_address_set_in_one_repository_is_enough(self):
        self.settings()
        r = self.repo()
        self.git(r, "config", "user.email", "ada@real.dev")
        self.commit(r, "one")
        self.pushed(r)
        self.assertEqual(self.look(), {"engine": {}})

    def test_a_bad_address_in_the_settings_is_not_trusted(self):
        r = self.repo()
        self.commit(r, "one", ("ada", "ada@localhost"))
        self.pushed(r)
        self.settings("[user]", "\temail = ada@localhost")
        code, _, err = self.run_tool(r)
        self.assertEqual(code, 2)
        self.assertIn("no address for you", err)
        self.git(r, "config", "user.email", "ada@real.dev")
        self.assertEqual(self.look(), {"engine": {"impossible": 1}})
        self.assertEqual(self.run_tool(r, "--email", "ada@localhost")[0], 2)

    def test_worktrees_count_once(self):
        r = self.repo()
        self.commit(r, "one")
        self.git(r, "worktree", "add", "-q", os.path.join(self.root, "code", "other"), "-b", "other")
        self.assertEqual(len(self.look()), 1)

    def test_github_pages_branch_counts(self):
        r = self.repo()
        self.commit(r, "one")
        self.pushed(r)
        self.git(r, "switch", "-qc", "gh-pages")
        self.commit(r, "site")
        self.pushed(r, "gh-pages", default=False)
        self.assertEqual(self.look(), {"engine": {}})

    def test_remotes_on_github(self):
        r = self.repo(url=None)
        for url, yes in [("git@github.com:ada/x.git", True), ("ssh://git@github.com/ada/x", True), ("https://token@github.com/ada/x", True),
                         ("ssh://git@ssh.github.com:443/ada/x.git", True), ("https://github.com.evil.dev/ada/x", False), ("https://gitlab.com/github.com/x", False)]:
            self.git(r, "config", "remote.origin.url", url)
            self.assertEqual(tool.github_remotes(r), {"origin": "ada/x"} if yes else {}, url)

    def fork(self, upstream):
        """One commit that was merged into the original, one that is only in the fork, one not pushed."""
        r = self.repo()
        self.git(r, "remote", "add", "upstream", upstream)
        self.commit(r, "merged")
        self.git(r, "update-ref", "refs/remotes/upstream/main", "main")
        self.commit(r, "only in the fork")
        self.pushed(r)
        self.commit(r, "local")
        return r

    def test_commits_in_a_fork_wait_for_the_original(self):
        self.fork("https://github.com/babbage/engine.git")
        self.assertEqual(self.look(), {"engine": {"fork": 1, "unpushed": 1}})

    def test_the_same_repository_twice_is_not_a_fork(self):
        self.fork("git@github.com:Ada/Engine.git")
        self.assertEqual(self.look(), {"engine": {"unpushed": 1}})

    def test_check_sets_the_exit_code(self):
        r = self.repo()
        self.commit(r, "one", ("ada", "ada@localhost"))
        self.assertEqual(self.run_tool(r, "--check")[0], 1)
        code, out, _ = self.run_tool(r)
        self.assertEqual(code, 0)
        self.assertIn("uncounted fix --from ada@localhost --to 'Your Name <ada@real.dev>'", out)

    def test_nothing_to_look_at(self):
        os.makedirs(os.path.join(self.root, "code"))
        code, _, err = self.run_tool(os.path.join(self.root, "code"))
        self.assertEqual(code, 2)
        self.assertIn("No Git repositories", err)


class Fixing(Case):
    OLD = ("ada", "ada@localhost")

    def history(self):
        """Good, bad, a side branch merged, and a colleague: [first commit, tip]."""
        r = self.repo()
        first = self.commit(r, "good from the start")
        self.commit(r, "bad one\n\nWith a body, and ünïcode.", self.OLD)
        self.git(r, "switch", "-qc", "side")
        self.commit(r, "side", self.OLD)
        self.git(r, "switch", "-q", "main")
        self.git(r, "commit", "-q", "--allow-empty", "-m", "by Bob", GIT_AUTHOR_NAME="Bob", GIT_AUTHOR_EMAIL="bob@real.dev")
        self.git(r, "merge", "-q", "--no-ff", "-m", "merge side", "side")
        os.chdir(r)
        return r, first, self.git(r, "rev-parse", "main")

    def test_makes_a_corrected_copy_and_leaves_the_rest(self):
        r, first, tip = self.history()
        before = self.git(r, "for-each-ref")
        code, out, err = self.run_tool("fix", "--from", "ada@localhost", "--to", "Ada <ada@real.dev>")
        self.assertEqual(code, 0, err)
        self.assertIn("2 commits corrected", out)
        new = "uncounted/main"
        self.assertEqual(self.git(r, "rev-parse", "main"), tip)
        self.assertEqual(self.git(r, "symbolic-ref", "--short", "HEAD"), "main")
        self.assertEqual([l for l in self.git(r, "for-each-ref").splitlines() if "uncounted/" not in l], before.splitlines())
        self.assertEqual(set(self.git(r, "log", "--format=%ae", new).split()), {"ada@real.dev", "bob@real.dev"})
        self.assertEqual(self.git(r, "diff", "main", new), "")
        same = "--format=%T %aI %cI %B"
        self.assertEqual(sorted(self.git(r, "log", same, "main").split("\n")), sorted(self.git(r, "log", same, new).split("\n")))
        self.assertEqual(self.git(r, "rev-list", "--count", "--merges", new), "1")
        self.assertIn(first, self.git(r, "rev-list", new), "commits before the first bad one keep their hash")
        self.git(r, "fsck", "--strict")

    def test_the_old_version_is_not_reported_after_a_fix(self):
        r, _, _ = self.history()
        self.run_tool("fix", "--from", "ada@localhost", "--to", "Ada <ada@real.dev>")
        self.git(r, "update-ref", "refs/remotes/origin/main", "uncounted/main")
        self.assertEqual(self.look(), {"engine": {}})

    def test_drops_signatures_it_breaks(self):
        raw = (b"tree 1\nauthor ada <ada@localhost> 1 +0000\ncommitter ada <ada@localhost> 1 +0000\n"
               b"gpgsig -----BEGIN-----\n abc\n \n -----END-----\nencoding latin1\n\nbody\n\ngpgsig in the message stays")
        new, changed, hit = tool.rewrite(raw, b"ada@localhost", (b"Ada", b"ada@real.dev"), {})
        self.assertTrue(changed and hit)
        self.assertEqual(new, b"tree 1\nauthor Ada <ada@real.dev> 1 +0000\ncommitter Ada <ada@real.dev> 1 +0000\nencoding latin1\n\nbody\n\ngpgsig in the message stays")

    def test_leaves_other_commits_byte_for_byte(self):
        raw = b"tree 1\nparent 2\nauthor Bob <bob@real.dev> 1 +0000\ncommitter Bob <bob@real.dev> 1 +0000\ngpgsig x\n y\n\nbody"
        self.assertEqual(tool.rewrite(raw, b"ada@localhost", (b"Ada", b"ada@real.dev"), {}), (raw, False, False))

    def test_refuses(self):
        r, _, _ = self.history()
        for args, why in [(["--from", "nobody@localhost", "--to", "Ada <ada@real.dev>"], "No commit"), (["--from", "ada@localhost", "--to", "Ada <ada@localhost>"], "cannot link"),
                          (["--from", "ada@localhost", "--to", "ada@real.dev"], "must look like"), (["--from", "ada@localhost", "--to", "Ada <ada@real.dev>", "--branch", "nope"], "no local branch")]:
            code, _, err = self.run_tool("fix", *args)
            self.assertEqual(code, 2, args)
            self.assertIn(why, err)
        self.assertNotIn("uncounted/", self.git(r, "for-each-ref"))
        self.assertEqual(self.run_tool("fix", "--from", "ada@localhost", "--to", "Ada <ada@real.dev>")[0], 0)
        self.assertIn("already exists", self.run_tool("fix", "--from", "ada@localhost", "--to", "Ada <ada@real.dev>")[2])


if __name__ == "__main__":
    unittest.main()
