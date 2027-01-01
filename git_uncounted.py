#!/usr/bin/env python3
"""Find the commits GitHub leaves off your contribution graph, and why.

    git uncounted [FOLDER ...]                       look, change nothing
    git uncounted fix --from OLD --to "Name <new>"   corrected copy of the history, on a new branch

Reads local Git data only. It never uses the network and never pushes.
"""
import argparse
import json
import os
import re
import subprocess
import sys

__version__ = "0.2.1"

SKIP = {"node_modules", "Library", "venv", "vendor", "target", "build", "dist", "__pycache__"}
# Addresses GitHub cannot link to anyone: no real domain, or one reserved for private and example use.
PRIVATE = re.compile(r"(^|\.)(localhost|localdomain|local|lan|home|internal|invalid|test|example|example\.(com|org|net))$", re.I)
IDENT = re.compile(rb"^(author|committer) (.*) ?<([^>]*)> (-?\d+ [+-]\d{4})$")

IMPOSSIBLE, UNLINKED, FORK, BRANCH, UNPUSHED, NO_REMOTE = "impossible", "unlinked", "fork", "branch", "unpushed", "no-remote"
WHY = {
    IMPOSSIBLE: "signed with an address GitHub cannot link to anyone",
    UNLINKED: "signed with your name but another address",
    FORK: "in what looks like a fork, and not in the original",
    BRANCH: "pushed, but not on the default branch",
    UNPUSHED: "not pushed yet",
    NO_REMOTE: "in a repository that is not on GitHub",
}


class Problem(Exception):
    """Something the user can act on; printed without a traceback."""


def git(repo, *args, data=None, check=True, env=None):
    p = subprocess.run(["git", "-C", repo, *args], input=data, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                       env={**os.environ, **env} if env else None)
    if p.returncode and check:
        raise Problem(f"git {args[0]} failed in {repo}: {p.stderr.decode(errors='replace').strip()}")
    return p.stdout if not p.returncode else b""


def text(repo, *args, **kw):
    return git(repo, *args, **kw).decode("utf-8", "replace").strip()


def can_link(email):
    """Whether an address could belong to a GitHub account at all."""
    name, at, host = email.strip().rpartition("@")
    return bool(at and name and "." in host and not PRIVATE.search(host))


def find_repos(folders, depth=6):
    """Every repository under the folders. Linked worktrees of one repository count once."""
    seen = set()
    for folder in folders:
        root = os.path.abspath(os.path.expanduser(folder))
        if not os.path.isdir(root):
            raise Problem(f"{folder} is not a folder")
        inside = text(root, "rev-parse", "--show-toplevel", check=False)
        starts = [inside] if inside else []
        if not starts:
            for path, dirs, files in os.walk(root):
                if ".git" in dirs or ".git" in files:
                    starts.append(path)
                    dirs[:] = []
                    continue
                deep = os.path.relpath(path, root).count(os.sep) + 1 >= depth
                dirs[:] = [] if deep else sorted(d for d in dirs if d not in SKIP and not d.startswith("."))
        for path in starts:
            common = text(path, "rev-parse", "--git-common-dir", check=False)
            key = os.path.realpath(os.path.join(path, common)) if common else None
            if key and key not in seen:
                seen.add(key)
                yield path


def github_remotes(repo):
    """{remote: "owner/name"} for every remote on github.com, in lower case."""
    found = {}
    for line in text(repo, "config", "--get-regexp", r"^remote\..*\.url$", check=False).splitlines():
        key, _, url = line.partition(" ")
        m = re.search(r"(?:^|@|//)(?:[^/@]*@)?(?:www\.|ssh\.)?github\.com(?::\d+/|[:/])/*(.+?)(?:\.git)?/*$", url, re.I)
        if m:
            found[key[len("remote."):-len(".url")]] = m[1].lower()
    return found


def github_remote(repo):
    """The remote on github.com you push to: origin if it is one, else the first."""
    found = github_remotes(repo)
    return "origin" if "origin" in found else next(iter(found), None)


def original(repo, remote):
    """The default branch of the repository this one was forked from, by the usual name "upstream", if it was fetched."""
    found = github_remotes(repo)
    if "upstream" in found and remote != "upstream" and found["upstream"] != found[remote]:
        return default_branch(repo, "upstream")
    return None


def default_branch(repo, remote):
    """The remote's default branch as far as this clone knows, or None."""
    head = text(repo, "symbolic-ref", "-q", f"refs/remotes/{remote}/HEAD", check=False)
    for ref in [head, f"refs/remotes/{remote}/main", f"refs/remotes/{remote}/master"]:
        if ref and text(repo, "rev-parse", "-q", "--verify", ref + "^{commit}", check=False):
            return ref
    return None


def commits(repo, *revs):
    """{hash: (author name, address, what stays the same in a corrected copy)}. Merges are left out: they have their own rules."""
    out = git(repo, "log", "--no-merges", "--no-mailmap", "--format=%H%x00%an%x00%ae%x00%T %at %s", *revs, "--", check=False)
    rows = (line.split("\0") for line in out.decode("utf-8", "replace").splitlines())
    return {r[0]: tuple(r[1:]) for r in rows if len(r) == 4}


def look(repo, emails, names):
    """Why each of your commits in one repository does not count."""
    remote = github_remote(repo)
    every = commits(repo, "--branches", "--remotes")
    main = default_branch(repo, remote) if remote else None
    # gh-pages counts as well as the default branch.
    counted = [r for r in [main, f"refs/remotes/{remote}/gh-pages"] if r and text(repo, "rev-parse", "-q", "--verify", r, check=False)]
    on_main = set(commits(repo, *counted)) if counted else set()
    pushed = set(commits(repo, f"--remotes={remote}")) if remote else set()
    source = original(repo, remote) if remote else None
    in_source = set(commits(repo, source)) if source else set()
    # The old version of a history that was already corrected is often still around, on a backup branch say.
    corrected = {same for _, email, same in every.values() if email.lower() in emails}
    mine, found = 0, {}
    for sha, (name, email, same) in every.items():
        known = email.lower() in emails
        alike = name.strip().casefold() in names
        if not known and same in corrected:
            continue
        if not can_link(email) and not known:
            why = IMPOSSIBLE
        elif not known and alike:
            why = UNLINKED
        elif not known:
            continue  # someone else's
        elif not remote:
            why = NO_REMOTE
        elif sha in in_source:
            why = None
        elif sha not in pushed:
            why = UNPUSHED
        elif source:
            why = FORK
        elif sha not in on_main:
            why = BRANCH
        else:
            why = None
        mine += 1
        if why:
            group = found.setdefault((why, email if why in (IMPOSSIBLE, UNLINKED) else ""), {"names": set(), "commits": []})
            group["names"].add(name)
            group["commits"].append(sha)
    return {
        "path": repo, "commits": mine, "default_branch": main and main.split("/", 3)[-1],
        "problems": [{"why": why, "email": email or None, "names": sorted(g["names"]), "count": len(g["commits"]), "commits": g["commits"]}
                     for (why, email), g in sorted(found.items(), key=lambda kv: -len(kv[1]["commits"]))],
    }


def identity(args, repos):
    """Your addresses and names: from the options, else from Git's settings, both the global ones and each repository's own."""
    def setting(key):
        everywhere = subprocess.run(["git", "config", "--global", "--get-all", key], stdout=subprocess.PIPE).stdout.decode("utf-8", "replace")
        return [v for s in [everywhere, *(text(r, "config", "--get-all", key, check=False) for r in repos)] for v in s.split("\n")]
    for e in args.email or []:
        if not can_link(e):
            raise Problem(f"GitHub cannot link {e} to any account, so it cannot be one of yours there.")
    # A setting such as me@localhost is the very problem to report, so it is not taken as one of your addresses.
    written = [e.strip() for e in (args.email or setting("user.email")) if can_link(e)]
    emails = {e.lower(): e for e in reversed(written)}  # compared in lower case, shown as written
    names = {n.strip().casefold() for n in (args.name or setting("user.name")) if n.strip()}
    return emails, names


def names_for(repos, emails):
    """Names you have used with your own addresses, so commits under a forgotten address can be recognised."""
    return {n.strip().casefold() for r in repos for n, e, _ in commits(r, "--branches", "--remotes").values() if e.lower() in emails}


def plural(n, word="commit"):
    return f"{n} {word}{'' if n == 1 else 's'}"


def report(results, emails, color):
    def paint(code, s):
        return f"\033[{code}m{s}\033[0m" if color else s
    lost, total, seen = 0, 0, {}
    for r in results:
        total += r["commits"]
        if not r["problems"]:
            continue
        print(paint("1", r["path"]))
        for p in r["problems"]:
            lost += p["count"]
            seen.setdefault(p["why"], []).append((r, p))
            who = f": {p['email'] or '(empty)'}, by {', '.join(p['names'])}" if p["why"] in (IMPOSSIBLE, UNLINKED) else ""
            print(f"  {paint('31', str(p['count']).rjust(5))}  {WHY[p['why']]}{who}")
        print()
    where = "1 repository" if len(results) == 1 else f"{len(results)} repositories"
    print(paint("1", f"{lost} of {plural(total)} in {where} not counted."))
    if seen:
        print("\nWhat to do")
    if UNLINKED in seen:
        print("  Another address of yours: add it at https://github.com/settings/emails. The old commits then count, and nothing is rewritten.")
    if IMPOSSIBLE in seen:
        r, p = seen[IMPOSSIBLE][0]
        to = next((e for e in emails.values() if can_link(e)), "you@example.com")
        print("  An address GitHub cannot link: make a corrected copy of the history, only if you wrote those commits:")
        print(f"    git -C {quote(r['path'])} uncounted fix --from {quote(p['email'] or '')} --to {quote('Your Name <' + to + '>')}")
    if FORK in seen:
        print("  In a fork: open a pull request. The commits count once they are merged into the original.")
    if BRANCH in seen:
        print("  Not on the default branch: merge the branch. Squash merges count once, for the squashed commit.")
    if UNPUSHED in seen:
        print("  Not pushed: git push.")
    if NO_REMOTE in seen:
        print("  Not on GitHub: create a repository there and push, if the work can be shared.")
    print("\nThis cannot see: a fork without an \"upstream\" remote, which addresses are on your account, or private work.")
    print("Private repositories only show if you turn on private contributions in your profile.")


def quote(s):
    return s if re.fullmatch(r"[\w@%+=:,./-]+", s) else "'" + s.replace("'", "'\\''") + "'"


def parse_ident(s):
    m = re.fullmatch(r"\s*([^<>\n]+?)\s*<([^<>\s]+)>\s*", s)
    if not m:
        raise Problem('--to must look like "Your Name <you@example.com>"')
    if not can_link(m[2]):
        raise Problem(f"GitHub cannot link {m[2]} to an account either")
    return m[1].encode(), m[2].encode()


def rewrite(raw, old, new, parents):
    """One commit object with the identity and parents replaced. Dates, message and files stay byte for byte."""
    head, sep, message = raw.partition(b"\n\n")
    out, changed, hit = [], False, False
    for line in head.split(b"\n"):
        key = line.split(b" ", 1)[0]
        if key == b"parent":
            was = line[7:].decode()
            now = parents.get(was, was)
            changed |= now != was
            line = b"parent " + now.encode()
        elif key in (b"author", b"committer"):
            m = IDENT.match(line)
            if m and m[3].strip().lower() == old:
                line, hit = m[1] + b" " + new[0] + b" <" + new[1] + b"> " + m[4], True
        out.append(line)
    if changed or hit:  # a signature covers the old contents, so it would no longer be valid
        kept, skipping = [], False
        for line in out:
            if not line.startswith(b" "):
                skipping = line.startswith((b"gpgsig ", b"gpgsig-sha256 "))
            if not skipping:
                kept.append(line)
        out = kept
    return b"\n".join(out) + sep + message, changed or hit, hit


def fix(args):
    repo = text(os.getcwd(), "rev-parse", "--show-toplevel")
    branch = args.branch or text(repo, "symbolic-ref", "-q", "--short", "HEAD", check=False)
    if not branch:
        raise Problem("You are not on a branch. Name one with --branch.")
    tip = text(repo, "rev-parse", "-q", "--verify", f"refs/heads/{branch}^{{commit}}", check=False)
    if not tip:
        raise Problem(f"There is no local branch called {branch}")
    if text(repo, "rev-parse", "--is-shallow-repository") == "true":
        raise Problem("This is a shallow clone. Run git fetch --unshallow first.")
    target = f"uncounted/{branch}"
    if text(repo, "rev-parse", "-q", "--verify", f"refs/heads/{target}", check=False):
        raise Problem(f"The branch {target} already exists. Look at it, then delete it with: git branch -D {target}")
    old, new = args.old.strip().lower().encode(), parse_ident(args.to)

    order = text(repo, "rev-list", "--reverse", "--topo-order", tip).split()
    moved, direct, unsigned = {}, 0, 0
    with subprocess.Popen(["git", "--no-replace-objects", "-C", repo, "cat-file", "--batch"], stdin=subprocess.PIPE, stdout=subprocess.PIPE) as reader:
        for sha in order:
            reader.stdin.write(sha.encode() + b"\n")
            reader.stdin.flush()
            size = int(reader.stdout.readline().split()[2])
            raw = reader.stdout.read(size)
            reader.stdout.read(1)
            fresh, changed, hit = rewrite(raw, old, new, moved)
            if not changed:
                continue
            made = git(repo, "hash-object", "-t", "commit", "-w", "--stdin", data=fresh).decode().strip()
            moved[sha] = made
            direct += hit
            unsigned += b"\ngpgsig" in raw.partition(b"\n\n")[0]
        reader.stdin.close()
    if not direct:
        raise Problem(f"No commit on {branch} is signed with {args.old!r}. Nothing was changed.")

    # Check the copy against the original before giving it a name.
    def shape(rev):
        return sorted(git(repo, "log", "-z", "--format=%T %at %ct %B", rev).split(b"\0"))
    if tip not in moved or shape(tip) != shape(moved[tip]):
        raise Problem("The copy does not match the original, so no branch was made. Please report this.")
    git(repo, "update-ref", "-m", "git-uncounted fix", f"refs/heads/{target}", moved[tip], "")

    print(f"Made the branch {target}: {plural(direct)} corrected, with the same files, dates and messages.")
    print(f"{branch} is unchanged, and nothing was pushed.")
    if unsigned:
        print(f"{plural(unsigned)} had a signature, which cannot survive a rewrite.")
    remote = github_remote(repo) or "origin"
    print(f"""
Look at it:
  git log {quote(target)}

To use it, keep the old version on GitHub and then replace {branch}. Everyone else with a clone has to clone again:
  git push {remote} {quote(branch + ':refs/heads/backup/' + branch)}
  git push --force-with-lease {remote} {quote(target + ':' + branch)}

To undo it all:
  git branch -D {quote(target)}""")
    return 0


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    try:
        if argv[:1] == ["fix"]:
            p = argparse.ArgumentParser(prog="git uncounted fix", description="Make a corrected copy of a branch. The branch itself is not changed.")
            p.add_argument("--from", dest="old", required=True, metavar="ADDRESS", help="the address to replace, such as me@localhost")
            p.add_argument("--to", required=True, metavar='"NAME <ADDRESS>"', help="your name and an address on your GitHub account")
            p.add_argument("--branch", help="the branch to copy (default: the current one)")
            return fix(p.parse_args(argv[1:]))
        p = argparse.ArgumentParser(prog="git uncounted", description="Find the commits GitHub leaves off your contribution graph, and why.",
                                    epilog='To correct an address, see: git uncounted fix --help')
        p.add_argument("folders", nargs="*", default=["."], metavar="FOLDER", help="where to look for repositories (default: here)")
        p.add_argument("--email", action="append", help="an address on your GitHub account; repeat for more (default: user.email in Git's settings)")
        p.add_argument("--name", action="append", help="a name you commit under; repeat for more (default: user.name in Git's settings)")
        p.add_argument("--json", action="store_true", help="print everything as JSON")
        p.add_argument("--check", action="store_true", help="exit with 1 if a commit is signed with the wrong address")
        p.add_argument("--version", action="version", version=__version__)
        args = p.parse_args(argv)
        repos = list(find_repos(args.folders))
        if not repos:
            raise Problem("No Git repositories found here.")
        emails, names = identity(args, repos)
        if not emails:
            raise Problem("Git has no address for you that GitHub could link. Say which ones are on your GitHub account:\n  git uncounted --email you@example.com\n"
                          "Your private one is at https://github.com/settings/emails, and looks like 123+name@users.noreply.github.com.")
        names |= names_for(repos, emails)
        results = [look(r, emails, names) for r in repos]
        if args.json:
            print(json.dumps({"version": __version__, "emails": sorted(emails.values()), "repositories": results}, indent=2))
        else:
            report(results, emails, sys.stdout.isatty() and not os.environ.get("NO_COLOR"))
        bad = any(p["why"] in (IMPOSSIBLE, UNLINKED) for r in results for p in r["problems"])
        return 1 if args.check and bad else 0
    except Problem as e:
        print(f"git-uncounted: {e}", file=sys.stderr)
        return 2
    except BrokenPipeError:
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
        return 0


if __name__ == "__main__":
    sys.exit(main())
