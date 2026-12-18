---
description: 작업 브랜치와 체크리스트를 만듭니다
argument-hint: <작업 내용>
allowed-tools: Bash(branch-manager:*), Bash(git status:*), Bash(git branch:*)
---

사용자가 시작하려는 작업: $ARGUMENTS

다음 순서로 작업 브랜치를 만드세요.

1. 작업 내용이 비어 있으면 무엇을 할지 사용자에게 먼저 물어보세요.
2. 브랜치 이름을 정하세요. 형식은 `<type>/<짧은-영어-kebab-case>`이고, type은 `feat`, `fix`, `refactor`, `docs`, `chore`, `test` 중 하나입니다. 예: `feat/login-ui`
3. 작업을 확인 가능한 단위로 나눠 체크리스트 항목을 3~7개 만드세요. 예: "로그인 폼 컴포넌트 작성", "입력값 검증 테스트 추가"
4. 다음 명령을 실행하세요. base는 기본으로 현재 브랜치입니다. 다른 브랜치에서 갈라져야 하면 `--base <브랜치>`를 붙이세요.
   ```
   branch-manager start --branch <이름> --goal "<작업 요약>" --item "<항목1>" --item "<항목2>" ...
   ```
   `branch-manager`를 찾을 수 없으면 `bash "${CLAUDE_PLUGIN_ROOT}/scripts/run.sh"`를 대신 쓰세요.
5. 만든 브랜치와 체크리스트를 사용자에게 짧게 보여 주세요.

작업하는 동안 지킬 것:
- 항목 하나를 끝낼 때마다 체크리스트 파일에서 `- [ ]`를 `- [x]`로 바꾸세요.
- 범위가 늘면 항목을 추가하세요.
- 의미 있는 단위로 커밋하세요.
