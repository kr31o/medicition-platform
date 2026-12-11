# Software Configuration Management (SCM)

## Repository and provenance
This repository is a local import of the supplied Medication and Pharmacy Management graduation project. The baseline tag `baseline-import` identifies the imported source snapshot. Repository preparation commits record actual setup work; they do not reconstruct earlier development history or attribute past commits to students. The team reports prior use of Git, but the original repository/history was not available. No GitHub remote, hosted permissions or automated checks have been verified at preparation time.

## Team responsibility and initial branches
The following assignments were confirmed by the project team. Branches are starting points for future changes, not evidence of earlier contributions.

| Team member | Responsibilities | Initial branches |
|---|---|---|
| Abdulkarim Mustafa Salaymeh (عبدالكريم مصطفى سلايمة) | Auth Service, Medication Service, database schemas and data | `feature/auth`, `feature/medication`, `chore/database` |
| Ali Qasem Al-Obaid (علي قاسم العبيد) | Pharmacy Service, Notification Service, report | `feature/pharmacy`, `feature/notification`, `docs/report` |
| Mohammad Ibrahim Al-Saeed (محمد ابراهيم السعيد) | Health Service, Order Service, frontend, API integration, seminars | `feature/health`, `feature/order`, `feature/frontend` |

## Proposed workflow
- `main` contains the shared baseline. Create short-lived task branches from an updated `main`; the initial service branches are available for onboarding.
- Configure each contributor's own name and verified GitHub email (or GitHub-provided noreply address) on their own computer before committing.
- Commit only actual changes, with clear messages, e.g. `fix(health): prevent duplicate dose registration` or `docs(api): clarify request parameters`. These examples are not existing commits.
- Push the task branch, open a pull request, request a teammate's review, record actual tests and resolve feedback before merging. Delete completed task branches when no longer needed.
- Recommend protecting `main` with at least one peer approval where GitHub plan/repository settings allow. No branch protection or approval is claimed until configured and verified on GitHub.
- Do not commit credentials, private signing keys, real patient data, uploaded prescriptions, or runtime logs. Review dataset redistribution rights and third-party asset licenses before sharing externally.

## Publish to GitHub
Create an empty private repository named `medication-platform` in the team's chosen owner account. Do not initialize with README, license or gitignore because this local repository already has a history. Authenticate using Git Credential Manager, GitHub CLI or SSH; never share passwords, personal access tokens, or private SSH keys in chat.

```powershell
git status
git log --oneline --decorate --all
git branch --list
git fsck --full
git remote add origin https://github.com/OWNER/medication-platform.git
git push -u origin main
git push origin --all
git push origin --tags
```

Replace `OWNER` with the actual GitHub username or organization. Invite the other two members via repository settings. Set the default branch to `main` and configure permissions and review rules. Verify the remote branches and tag after publishing. A `CODEOWNERS` file can be added after the GitHub usernames and eligible permissions are confirmed.

## Report evidence
Record the actual repository URL (private if appropriate), the baseline hash, current branches, genuine commits, and screenshots or command outputs captured after publication. Distinguish the historical use of Git reported by the team from the newly established repository and proposed future review workflow.
