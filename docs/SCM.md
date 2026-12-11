# Software Configuration Management (SCM)

## Repository and provenance
This repository is a local import of the supplied Medication and Pharmacy Management graduation project. The baseline tag `baseline-import` identifies the imported source snapshot. Repository preparation commits record actual setup work; they do not reconstruct earlier development history or attribute past commits to students. The team reports prior use of Git, but the original repository/history was not available. The public remote `https://github.com/kr31o/medicition-platform` was verified before publication; the owner has push/admin access. The other members had read access at that check. The owner confirmed permission to publish the supplied project data. Source validation is configured, but hosted execution is not yet verified.

## Team responsibility and initial branches
The following assignments were confirmed by the project team. Branches are starting points for future changes, not evidence of earlier contributions.

| Team member | Responsibilities | Initial branches |
|---|---|---|
| @kr31o — Abdulkarim Mustafa Salaymeh (عبدالكريم مصطفى سلايمة) | Auth Service, Medication Service, database schemas and data | `feature/auth`, `feature/medication`, `chore/database` |
| @ali556o — Ali Qasem Al-Obaid (علي قاسم العبيد) | Pharmacy Service, Notification Service, report | `feature/pharmacy`, `feature/notification`, `docs/report` |
| @qpdb2003-eng — Mohammad Ibrahim Al-Saeed (محمد ابراهيم السعيد) | Health Service, Order Service, frontend, API integration, seminars | `feature/health`, `feature/order`, `feature/frontend` |

## Proposed workflow
- `main` contains the shared baseline. Create short-lived task branches from an updated `main`; the initial service branches are available for onboarding.
- Configure each contributor's own name and verified GitHub email (or GitHub-provided noreply address) on their own computer before committing.
- Commit only actual changes, with clear messages, e.g. `fix(health): prevent duplicate dose registration` or `docs(api): clarify request parameters`. These examples are not existing commits.
- Push the task branch, open a pull request, request a teammate's review, record actual tests and resolve feedback before merging. Delete completed task branches when no longer needed.
- Recommend protecting `main` with at least one peer approval where GitHub plan/repository settings allow. No branch protection or approval is claimed until configured and verified on GitHub.
- Do not commit credentials, private signing keys, real patient data, uploaded prescriptions, or runtime logs. Review dataset redistribution rights and third-party asset licenses before sharing externally.

## Publish to GitHub
The target is the existing public repository `kr31o/medicition-platform` (exact spelling). Keep the original local history and do not force-push. Authenticate on the owner's computer using Git Credential Manager; never share passwords, personal access tokens, or private SSH keys in chat.

```powershell
git status
git log --oneline --decorate --all
git branch --list
git fsck --full
git push -u origin main
git push origin --all
git push origin --tags
```

The remote origin is configured locally. Invite `ali556o` and `qpdb2003-eng` through repository settings, grant write access, and verify acceptance. CODEOWNERS records intended owners; GitHub enforces ownership only for eligible collaborators. Configure a main-branch rule requiring peer review where supported, after validating the first push. The Source validation workflow checks syntax, not runtime behavior. The three open onboarding/review tasks are [#1](https://github.com/kr31o/medicition-platform/issues/1), [#2](https://github.com/kr31o/medicition-platform/issues/2), and [#3](https://github.com/kr31o/medicition-platform/issues/3).

## Report evidence
Record the actual repository URL (private if appropriate), the baseline hash, current branches, genuine commits, and screenshots or command outputs captured after publication. Distinguish the historical use of Git reported by the team from the newly established repository and proposed future review workflow.
