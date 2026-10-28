# Four workstreams and integration workflow

This foundation was prepared using parallel subagents with explicitly disjoint file
ownership. The root integrator owns contracts/root files and resolves integration.
Four specialized implementation briefs are in docs/tasks/. These tasks are ready
for separate Codex sessions; foundation preparation does not authorize competing
edits to shared files. Read AGENTS.md before work.

## Shared workspace mode
Use the ownership table in AGENTS.md. Each agent modifies only assigned paths and
sends a file list, contract assumptions and executed tests to the integrator. Root
package manifests, shared contracts and architecture require explicit integrator
handoff. A task's documentation exceptions do not grant permission for other docs.
The integrator stages reviewed paths, validates and commits small slices.

## Optional isolated worktrees
After the initial foundation commit, the integrator can create worktrees with the
following PowerShell commands from A:\PixelRAG-AI. They are instructions, not a claim
that these extra checkouts already exist. Shared workspace mode was sufficient for
Day 1 and avoids unnecessary duplicate dependency installation.

```powershell
git worktree add -b agent/frontend ..\PixelRAG-frontend main
git worktree add -b agent/ai ..\PixelRAG-ai-engine main
git worktree add -b agent/backend ..\PixelRAG-backend main
git worktree add -b agent/devops-qa ..\PixelRAG-devops-qa main
```

Open each checkout in a separate session with its task file. Worktrees still honor
ownership and the same contract. Never copy .env or credentials into Git. Every
worktree runs its own locked install. Integrator reviews commits, then cherry-picks
one small verified change at a time into main and runs relevant checks. Pull/rebase
the integrated main before subsequent work; resolve conflicts jointly, not by
discarding another agent's files. Do not commit or merge while a shared-file owner
is still editing that file.

## Handoff format
State implemented behavior; changed paths; contract or migration changes requested;
commands actually run with results; pending GPU/provider/Supabase checks; blockers.
Send source-level research as such. Do not report a working feature from fixtures
or mock providers. Root reviews the first real AVL result before optional scope.
