---
description: 현재 작업을 점검하고 부모 브랜치로 병합하거나 PR을 올립니다
argument-hint: "[--force] [--skip-tests]"
allowed-tools: Bash(branch-manager:*), Bash(git status:*), Bash(git log:*), Bash(git diff:*)
---

현재 작업 브랜치를 마무리합니다. 추가 옵션: $ARGUMENTS

1. 먼저 점검만 실행하세요: `branch-manager done $ARGUMENTS`
   (`branch-manager`를 찾을 수 없으면 `bash "${CLAUDE_PLUGIN_ROOT}/scripts/run.sh" done ...`를 쓰세요.)
2. 결과에 `[!!]` 항목이 있으면 이유를 설명하고 해결 방법을 제안하세요.
   - 커밋되지 않은 변경이 있으면 변경 내용을 요약해 커밋을 제안합니다.
   - 체크리스트가 남아 있으면 남은 항목을 마저 할지 묻습니다. `--force`는 사용자가 명시적으로 원할 때만 씁니다.
   - 충돌이 있으면 현재 브랜치에서 `git merge <base>`로 충돌을 해결하자고 제안합니다.
   - 테스트가 실패하면 실패 원인을 보고 고칩니다.
3. 점검을 통과하면 출력된 **실행 계획**을 사용자에게 보여 주고 진행할지 물어보세요.
4. 사용자가 승인한 경우에만 `branch-manager done --yes $ARGUMENTS`를 실행하세요.
   - 로컬 병합 모드: 병합 결과와 현재 브랜치를 알려 주세요.
   - PR 모드(base가 보호 브랜치): 브랜치를 푸시한 뒤 출력된 PR 링크를 사용자에게 전달하세요. PR 병합은 하지 마세요.
