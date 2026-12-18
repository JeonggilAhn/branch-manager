---
description: 현재 작업 진행률과 관리 중인 브랜치 트리를 보여 줍니다
allowed-tools: Bash(branch-manager:*)
---

`branch-manager status`를 실행하고 결과를 사용자에게 보여 주세요.
(`branch-manager`를 찾을 수 없으면 `bash "${CLAUDE_PLUGIN_ROOT}/scripts/run.sh" status`를 쓰세요.)

그다음 한두 문장으로 정리하세요: 지금 무엇을 하는 중인지, 다음에 할 일은 무엇인지, 마무리(`/branch-manager:done`)할 수 있는 상태인지.
