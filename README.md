# branch-manager

> Claude Code가 **보호 브랜치를 지키며 작업 브랜치를 만들고**, 체크리스트가 끝나면 **부모 브랜치 병합이나 PR로 마무리를 먼저 제안**하는 플러그인입니다.

PR을 만들어 주는 명령어는 이미 많습니다. branch-manager는 그보다 **브랜치의 시작부터 끝까지**를 다룹니다.

- **시작:** `main`에서 바로 코드를 고치려 하면 막고, 작업 브랜치와 체크리스트를 만들게 합니다.
- **진행:** 체크리스트로 진행률을 추적하고, 위험한 git 명령은 실행 전에 확인을 받습니다.
- **완료 감지:** 체크리스트를 다 끝내고 커밋까지 마치면 Claude가 먼저 마무리하자고 제안합니다.
- **마무리:** 파생 브랜치는 부모 브랜치에 병합하고, `main`처럼 보호된 브랜치로는 PR을 올립니다.

```
main ◀── PR (보호 브랜치)
  └─ feat/login ◀── 로컬 병합
       ├─ feat/login-ui    (파생 브랜치)
       └─ feat/login-api   (파생 브랜치)
```

## 설치

```bash
claude plugin marketplace add JeonggilAhn/branch-manager
claude plugin install branch-manager@branch-manager
```

**필요한 것**
- git 2.23 이상 (충돌 사전 확인은 2.38 이상)
- Python 3.8 이상 (표준 라이브러리만 씁니다)
- bash (Windows는 Git Bash)

## 사용법

### 1. 작업 시작: `/branch-manager:start <작업 내용>`

```
/branch-manager:start 로그인 화면 UI 만들기
```

Claude가 브랜치 이름(`feat/login-ui`)과 체크리스트 3~7개를 정해서 브랜치를 만듭니다. 지금 있는 브랜치가 base가 되므로, `feat/login`에서 시작하면 그 파생 브랜치가 됩니다.

체크리스트는 `.claude/branch-manager/tasks/<브랜치>.md`에 저장됩니다. Claude는 항목을 끝낼 때마다 `[x]`로 체크합니다.

```markdown
---
branch: feat/login-ui
base: feat/login
goal: 로그인 화면 UI
status: in-progress
created: 2026-12-18 10:30
---
# 로그인 화면 UI

## 체크리스트

- [x] 로그인 폼 컴포넌트 작성
- [ ] 입력값 검증
- [ ] 스타일 적용
```

### 2. 진행 상황: `/branch-manager:status`

```
현재 브랜치: feat/login-ui
작업: 로그인 화면 UI  (base: feat/login)
진행: 1/3  [###.......]  상태: in-progress

관리 중인 브랜치:
main
`- feat/login  2/4
   |- feat/login-api  0/2
   `- feat/login-ui  1/3  <- 현재
```

### 3. 마무리: `/branch-manager:done`

Claude가 먼저 점검을 실행하고, 결과와 실행 계획을 보여 준 뒤 **확인을 받고 나서** 실행합니다.

```
마무리 점검: feat/login-ui -> feat/login  [로컬 병합 (no-ff)]
  [OK] 커밋되지 않은 변경 없음
  [OK] 체크리스트 3/3 완료
  [OK] 테스트 통과 (pytest -q)
  [OK] 'feat/login'와 충돌 없음

실행 계획:
  1. git switch feat/login
  2. git merge --no-ff feat/login-ui
  3. git branch -d feat/login-ui
  4. 체크리스트 보관: .claude/branch-manager/archive/feat/login-ui.md
```

| base 종류 | 마무리 방식 |
|---|---|
| 일반 브랜치 (`feat/login` 등) | 로컬 병합 → 작업 브랜치 삭제 → 체크리스트 보관 → 하위 브랜치의 base를 한 단계 위로 연결 |
| 보호 브랜치 (`main` 등) | `git push -u origin <브랜치>` → 제목과 체크리스트가 채워진 **GitHub PR 생성 링크** 안내 (PR 병합은 사람이 합니다) |

`/branch-manager:start`나 `/branch-manager:done`을 직접 입력하지 않아도, 체크리스트를 모두 끝내고 커밋하면 Claude가 *"마무리할까요?"* 라고 먼저 묻습니다.

## 훅이 하는 일

| 이벤트 | 동작 |
|---|---|
| `SessionStart` | 현재 브랜치, 진행 중인 작업, 남은 항목, 체크리스트 위치를 Claude에게 알립니다. |
| `PreToolUse` (Edit, Write) | 보호 브랜치에서 파일을 수정하려 하면 **차단**하고 브랜치를 만드는 방법을 안내합니다. 커밋이 하나도 없는 저장소의 초기 작업은 허용합니다. |
| `PreToolUse` (Bash) | 강제 푸시, 보호 브랜치로 직접 푸시, `branch -D`, `reset --hard`, `clean -f`, 보호 브랜치에서의 commit·merge·rebase를 실행하기 전에 **사용자 확인**을 받습니다. |
| `Stop` | 체크리스트를 모두 끝내고 커밋까지 마쳤으면 마무리를 제안합니다. 같은 커밋에서는 한 번만 제안합니다. |

훅에서 오류가 나도 작업은 막지 않습니다(항상 exit 0). Python을 찾지 못해도 마찬가지입니다.

## 설정 (선택)

프로젝트 루트에 `.claude/branch-manager.json`을 만들면 기본값을 덮어씁니다. 팀원과 같은 규칙을 쓰려면 이 파일을 커밋하세요.

```json
{
  "protected": ["main", "master", "develop"],
  "guard": "deny",
  "gitGuard": true,
  "branchPrefix": "feat/",
  "mergeStyle": "no-ff",
  "deleteAfterMerge": true,
  "localMergeToProtected": false,
  "testCommand": "pytest -q",
  "suggestOnStop": true,
  "trackTasksInGit": false
}
```

| 키 | 기본값 | 설명 |
|---|---|---|
| `protected` | `main`, `master`, `develop` | 직접 수정을 막을 브랜치 |
| `guard` | `deny` | 보호 브랜치에서 파일 수정 시 `deny`(차단), `ask`(확인), `off` |
| `gitGuard` | `true` | 위험한 git 명령을 실행하기 전에 확인 |
| `branchPrefix` | `feat/` | 이름에 `/`가 없을 때 붙일 접두사 |
| `mergeStyle` | `no-ff` | `no-ff`, `squash`, `ff` |
| `deleteAfterMerge` | `true` | 병합 후 작업 브랜치 삭제 |
| `localMergeToProtected` | `false` | `true`면 보호 브랜치에도 PR 대신 로컬 병합 (혼자 하는 프로젝트용) |
| `testCommand` | 없음 | 마무리 점검 때 실행할 테스트. 실패하면 마무리를 막습니다. |
| `suggestOnStop` | `true` | 작업 완료를 감지하면 마무리 제안 |
| `trackTasksInGit` | `false` | `false`면 체크리스트를 `.git/info/exclude`에 등록해 커밋하지 않습니다. 팀이 진행 상황을 공유하려면 `true`로 두세요. |

## 터미널에서 직접 쓰기

Claude 밖에서도 같은 명령을 쓸 수 있습니다.

```bash
python scripts/bm.py start --branch feat/login-ui --goal "로그인 UI" --item "폼" --item "검증"
python scripts/bm.py status
python scripts/bm.py done          # 점검만
python scripts/bm.py done --yes    # 실행
```

## 개발

```bash
python -m unittest discover -s tests -v
```

테스트는 임시 git 저장소를 만들어 CLI와 훅을 실제로 실행합니다.

## 로드맵

- [x] v1: 보호 브랜치 수정 차단, 체크리스트, 부모 브랜치 추적, 로컬 병합, PR 링크, 완료 감지
- [ ] v2: `gh` CLI로 PR 직접 생성, PR 상태 확인
- [ ] v3: 원격에서 병합된 브랜치와 오래 방치된 브랜치 정리 제안

## 라이선스

MIT
