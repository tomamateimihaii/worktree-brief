# Worktree Brief

See what needs attention across the linked worktrees of a Git repository. Worktree Brief prints each checkout's branch, staged and unstaged changes, untracked files, conflicts, and upstream divergence in one report.

## Run from a checkout

Requires Python 3.11+ and Git 2.36+. From the Worktree Brief source directory, pass the path to a Git repository.

```sh
python src/worktree_brief.py --repo path/to/a/git/repository
```

Install the `worktree-brief` command into your current Python environment with `python -m pip install .`. Run it from inside any checkout, or pass its location with `--repo`. Add `--format json` for scriptable output.

```sh
worktree-brief --repo path/to/a/git/repository --format json
```

## Example

```markdown
# Worktree brief

- ` main ` · clean · tracks ` origin/main ` (+0/-0)
  - ` C:/src/project `
- ` feature/import ` · 1 staged, 2 unstaged, 1 untracked · no upstream
  - ` C:/src/project import `
```

The report includes detached, locked, bare, and prunable worktrees. It reads local Git status and uses the upstream references already available in the repository. A file with both staged and unstaged edits contributes to both counts. Git's ignore rules apply to untracked files.

Exit code `0` means the report completed, including reports with changes or conflicts. Exit code `1` means status could not be collected for at least one worktree and the rest of the report is available. Exit code `2` means the tool could not list the worktrees or the command-line arguments were invalid.

## Develop

The tests create disposable Git repositories and exercise the command-line interface.

```sh
python -m unittest discover -s tests -v
```

The parser uses Git's documented porcelain formats. [Worktree list](https://git-scm.com/docs/git-worktree#_porcelain_format) · [Git status](https://git-scm.com/docs/git-status#_porcelain_format_version_2)
