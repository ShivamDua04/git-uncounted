# git-uncounted

**Your GitHub graph is missing commits. This finds them, says why, and fixes the ones it can.**

```
$ git uncounted ~/code

/Users/ada/code/engine
    117  signed with an address GitHub cannot link to anyone: ada@localhost, by ada
     12  pushed, but not on the default branch

129 of 340 commits in 5 repositories not counted.

What to do
  An address GitHub cannot link: make a corrected copy of the history, only if you wrote those commits:
    git -C /Users/ada/code/engine uncounted fix --from ada@localhost --to 'Your Name <ada@real.dev>'
  Not on the default branch: merge the branch. Squash merges count once, for the squashed commit.
```

One Python file, no dependencies. It reads local Git data, never uses the network and never pushes.

## Install

With [uv](https://docs.astral.sh/uv/) or [pipx](https://pipx.pypa.io):

    uv tool install git+https://github.com/ShivamDua04/git-uncounted
    pipx install git+https://github.com/ShivamDua04/git-uncounted

Needs Python 3.9 or newer, and Git. Once installed, Git finds it as `git uncounted`.

## Look

    git uncounted                 # this repository, or every repository below this folder
    git uncounted ~/code ~/work   # several places
    git uncounted --email me@home.dev --email 123+me@users.noreply.github.com

Tell it every address on your GitHub account with `--email`. Without it, the `user.email` in Git's settings is used, both the global one and each repository's own.

| It says | Why GitHub leaves it out | What helps |
|---|---|---|
| an address GitHub cannot link | `me@localhost` or `me@MacBook.local` cannot be added to an account | `git uncounted fix` |
| your name but another address | The address is not on your account, as far as you told it | [Add the address](https://github.com/settings/emails). Nothing is rewritten |
| in what looks like a fork | Commits in a fork only count once the original has them. Needs a remote called `upstream`, fetched | Open a pull request |
| not on the default branch | Only the default branch and `gh-pages` count | Merge it |
| not pushed yet | GitHub has not seen it | `git push` |
| not on GitHub | The same | Publish it, if it can be shared |

The rules are GitHub's own: [troubleshooting missing contributions](https://docs.github.com/en/account-and-profile/how-tos/contribution-settings/troubleshooting-missing-contributions).

`--json` prints everything for scripts. `--check` exits with 1 when a commit has the wrong address, for a hook or CI.

## Fix

    git uncounted fix --from ada@localhost --to "Ada <ada@real.dev>"

This makes a corrected copy on a new branch, `uncounted/main`. Your branch is not touched, and nothing is pushed.

- Files, dates and messages stay exactly the same, and that is checked before the branch is made.
- Only commits signed with that address change, and the ones built on top of them. Earlier commits keep their hash.
- Signatures on changed commits are removed, because they would no longer be valid.
- It prints how to use the copy, how to keep a backup, and how to undo it.

Rewriting shared history means everyone with a clone has to clone again. **Only correct commits you wrote.** This is for getting credit for your work, not for taking someone else's or inventing any.

## What it cannot see

- A fork that has no `upstream` remote. Add one with `git remote add upstream URL` and run `git fetch upstream`.
- Which addresses are on your account. It only knows what you tell it.
- Merge commits, which it leaves out of the counts.
- Private work is hidden on your profile unless you [turn on private contributions](https://docs.github.com/en/account-and-profile/how-tos/contribution-settings).

GitHub can take up to 24 hours to update your graph.

## Help out

Bug reports and ideas are welcome in [issues](https://github.com/ShivamDua04/git-uncounted/issues). To run the tests:

    python3 -m unittest discover -s tests

MIT licence.
