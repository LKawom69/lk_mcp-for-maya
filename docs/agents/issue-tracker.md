# Issue tracker: GitHub

Issues and specs for this repo live as GitHub issues. Use the `gh` CLI for all operations.

## Conventions

- **Create an issue**: `gh issue create --title "..." --body "..."`. Use a heredoc for multi-line bodies.
- **Read an issue**: `gh issue view <number> --comments`, filtering comments by `jq` and also fetching labels.
- **List issues**: `gh issue list --state open --json number,title,body,labels,comments --jq '[.[] | {number, title, body, labels: [.labels[].name], comments: [.comments[].body]}]'` with appropriate `--label` and `--state` filters.
- **Comment on an issue**: `gh issue comment <number> --body "..."`
- **Apply / remove labels**: `gh issue edit <number> --add-label "..."` / `--remove-label "..."`
- **Close**: `gh issue close <number> --comment "..."`
- **Point a duplicate child ticket back at the original**: when a parent spec splits a defect into a **new** child ticket instead of reusing the existing defect ticket, the child body must carry `Also closes #<original>`, and the pull request that lands the child repeats it as a closing keyword in its own description. GitHub reads a closing keyword only from a pull request's own description, which counts only when the PR targets the default branch, or from a commit merged into that branch — one keyword per issue — so a pointer that lives only in the ticket body closes nothing, and naming the original in the description without the keyword closes nothing either: PR #129 opened with `Closes #121 (defect record: #97)`, its merge (`b1e626b`) closed #121, and #97 waited four hours for a hand-written closeout.

Infer the repo from `git remote -v`; `gh` does this automatically when run inside a clone.

## Pull requests as a triage surface

**PRs as a request surface: no.** _(Set to `yes` if this repo treats external PRs as feature requests; `/triage` reads this flag.)_

When set to `yes`, PRs run through the same labels and states as issues, using the `gh pr` equivalents:

- **Read a PR**: `gh pr view <number> --comments` and `gh pr diff <number>` for the diff.
- **List external PRs for triage**: `gh pr list --state open --json number,title,body,labels,author,authorAssociation,comments` then keep only `authorAssociation` of `CONTRIBUTOR`, `FIRST_TIME_CONTRIBUTOR`, or `NONE` (drop `OWNER`/`MEMBER`/`COLLABORATOR`).
- **Comment / label / close**: `gh pr comment`, `gh pr edit --add-label`/`--remove-label`, `gh pr close`.

GitHub shares one number space across issues and PRs, so a bare `#42` may be either: resolve with `gh pr view 42` and fall back to `gh issue view 42`.

## Landing a PR

- **Land as a squash commit**: `gh pr merge <number> --squash --delete-branch`. The slice lands as one commit on `main` and the finished head branch is deleted in the same step; GitHub's own `refs/pull/<n>/head` keeps the original commits addressable if a ticket comment needs to name them.
- **Where the archive lives**: `deleteBranchOnMerge` stays off in repo settings, but the merge command deletes the finished head branch itself via `--delete-branch`, so no branch is left behind. A changelog or ticket comment cites the squash commit on `main` and GitHub's own `refs/pull/<n>/head`, which survives a branch deletion; no branch is needed to keep a merged slice addressable.
- **Clear `BEHIND` without force-pushing**: `gh api -X PUT repos/<owner>/<repo>/pulls/<number>/update-branch` — it answers `202 Accepted`, which by definition means the work is not finished, so the merge commit may not be there yet: re-fetch and confirm `headRefOid` moved before reading, reviewing, or merging (a `403`/`422` leaves the head where it was). `/update` 404s, and merging `main` in locally means applying the branch, which a shared GitButler workspace makes unsafe.
- **Review-thread state lives in GraphQL only**: `gh pr view` reports no resolution state, so read it with `gh api graphql -f query='{repository(owner:"<owner>",name:"<repo>"){pullRequest(number:<n>){reviewThreads(first:100){pageInfo{hasNextPage endCursor}nodes{isResolved path}}}}}'`. `first:` caps at 100 and a thread past the window is dropped without notice, so when `hasNextPage` is true re-run with `after:"<endCursor>"`. CodeRabbit resolves its own thread once the fix lands, so a thread that still looks open on the first read may already be settled.

## When a skill says "publish to the issue tracker"

Create a GitHub issue.

## When a skill says "fetch the relevant ticket"

Run `gh issue view <number> --comments`.

**Read each acceptance criterion against the baseline tree before writing anything.** A sibling ticket's review rounds can land part of this ticket: #91's documentation commits had already closed four of #93's five criteria, and #93's baseline (`a94425f`, `main` when its work started) already contained the merge that landed #91 (`76f3ada`, PR #104). `git show <baseline-sha>:<path>` settles that in one call. A blocker being *closed* only proves it closed; its code reaches your tree through a merge commit — confirm that merge is an ancestor of the baseline you start from (`git merge-base --is-ancestor <blocker-merge-sha> <baseline-sha>`). Then name the commit that closes each criterion in the ticket's closeout comment.

## Wayfinding operations

Used by `/wayfinder`. The **map** is a single issue with **child** issues as tickets.

- **Map**: a single issue labelled `wayfinder:map`, holding the Notes / Decisions-so-far / Fog body. `gh issue create --label wayfinder:map`.
- **Child ticket**: an issue linked to the map as a GitHub sub-issue (`gh api` on the sub-issues endpoint). Where sub-issues aren't enabled, add the child to a task list in the map body and put `Part of #<map>` at the top of the child body. Labels: `wayfinder:<type>` (`research`/`prototype`/`grilling`/`task`). Once claimed, the ticket is assigned to the driving dev.
- **Blocking**: GitHub's **native issue dependencies**, the canonical, UI-visible representation. Add an edge with `gh api --method POST repos/<owner>/<repo>/issues/<child>/dependencies/blocked_by -F issue_id=<blocker-db-id>`, where `<blocker-db-id>` is the blocker's numeric **database id** (`gh api repos/<owner>/<repo>/issues/<n> --jq .id`, _not_ the `#number` or `node_id`). GitHub reports `issue_dependencies_summary.blocked_by` (open blockers only, the live gate). Where dependencies aren't available, fall back to a `Blocked by: #<n>, #<n>` line at the top of the child body. A ticket is unblocked when every blocker is closed.
- **Frontier query**: list the map's open children (`gh issue list --state open`, scoped to the map's sub-issues / task list), drop any with an open blocker (`issue_dependencies_summary.blocked_by > 0`, or an open issue in the `Blocked by` line) or an assignee; first in map order wins.
- **Claim**: `gh issue edit <n> --add-assignee @me`, the session's first write.
- **Resolve**: `gh issue comment <n> --body "<answer>"`, then `gh issue close <n>`, then append a context pointer (gist + link) to the map's Decisions-so-far.
