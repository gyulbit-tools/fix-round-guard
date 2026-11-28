# fix-round-guard

같은 파일이 검토 라운드마다 대상으로 되돌아오는데도 에이전트가 그 자리에서 또 고치는 일을 막는 Claude Code와 Codex용 훅이에요.

[English README](README.md)

## 푸는 문제

에이전트가 일을 하고, 라운드가 끝날 때마다 검토자(다른 에이전트, 레드팀 프롬프트, 검토 스크립트)가 결함을 찾아요. 에이전트가 고치고, 다시 검토하고, 또 고쳐요. 같은 파일이 2라운드, 3라운드, 4라운드째 검토 대상이면 그 수리는 대개 덧댄 패치예요. 지난 지적만 그 자리에서 막고 원인은 그대로 둬요.

이 훅은 그 패턴을 눈에 보이는 멈춤으로 바꿔요.

1. `ledger` 훅이 검토 호출을 봐요. 검토마다 본 파일 목록이 있고, 훅이 검토 한 건당 한 줄을 장부에 덧붙여요.
2. `check` 훅이 파일 편집을 봐요. 고치려는 파일이 **최근 7일 안에 같은 작업의 서로 다른 라운드 둘 이상**에서 검토 대상이었으면, 첫 시도는 알림과 함께 통과하고 두 번째 시도부터 막아요. 그 파일에 새 라운드(또는 새 묶음 단위)가 생기면 알림 한 번부터 다시 세요.
3. 통과하는 길은 문서 한 줄이에요. 묶음 목록 파일에 `open-bundle: <절대 경로>` 줄을 적으면 「이 파일의 수리는 그 자리 패치가 아니라 한 묶음으로 계획했다」는 근거가 돼서 편집이 통과해요.

넘을 수 없는 문이 아니라 기록이 남는 과속방지턱이에요. 무엇이 묶음인지는 사람이나 에이전트가 정하고, 훅은 파일이 두 라운드에 걸린 뒤 같은 라운드 안에서 두 번째로 그 자리를 고치기 전에 그 결정이 적혀 있게만 해요. 라운드마다 한 번 고치는 것은 늘 알림과 함께 통과해요([README.md](README.md#modes)의 Counting detail).

## 하는 일과 하지 않는 일

- 알아볼 수 있는 검토만 세요([알아보는 검토](README.md#which-reviews-are-recognised)). 못 알아본 검토는 세지 않고, 명령 글에 검토 진입점이 보이면 한 줄 알림을 내요.
- `Edit`, `Write`, `MultiEdit`, `NotebookEdit`, Codex `apply_patch`만 봐요. 셸 명령으로 쓴 파일은 못 봐요.
- 불확실하면 통과해요. `check` 모드에서 오류, 읽을 수 없는 목록, 잠금 실패, 0.8초 초과는 모두 출력 없이 통과예요. 거기서 하나만 달라요. 시도 횟수 저장은 판정을 출력한 뒤라서, 저장이 실패하면 이미 낸 판정은 그대로이고 그 시도만 세지 않아요(아래 「한계」). `ledger` 모드는 막지 않아요. 잠금이나 시간 상한 때문에 장부를 못 적으면, 시간이 남았을 때 그 검토를 세지 못했다는 알림을 내요.
- 정상 작업 흐름의 정직한 실수를 막으려는 것이고, 일부러 꾸민 입력은 범위 밖이에요.

## 설치와 설정

Windows에서 Python 3.8 이상으로 돌려요. 시험은 3.14에서만 했고, 더 낮은 판은 훅과 시험의 문법만 확인했어요. 잠금이 `msvcrt`이고 경로는 드라이브 글자나 UNC 꼴(`\\server\share\...`, `//server/share/...`)만 읽어요. 외부 패키지는 없어요.

```sh
git clone https://github.com/gyulbit-tools/fix-round-guard
```

데이터 폴더 `~/.config/fix-round-guard/`는 훅이 처음 무언가를 쓸 때(장부 줄, 상태, 로그) 생겨요. 판정할 것이 없는 보통 편집만으로는 생기지 않아요. 설정 파일을 쓰려면 직접 그 폴더에 `config.json`을 두세요.

Claude Code(`~/.claude/settings.json`):

```json
{
  "hooks": {
    "PreToolUse": [
      { "matcher": "PowerShell|Bash|Agent|Task",
        "hooks": [ { "type": "command", "command": "python -I \"C:/path/to/fix_round_guard.py\" ledger", "timeout": 10 } ] },
      { "matcher": "Edit|Write|MultiEdit|NotebookEdit",
        "hooks": [ { "type": "command", "command": "python -I \"C:/path/to/fix_round_guard.py\" check", "timeout": 10 } ] }
    ]
  }
}
```

Codex(`~/.codex/hooks.json`):

```json
{
  "hooks": {
    "PreToolUse": [
      { "matcher": "apply_patch",
        "hooks": [ { "type": "command", "command": "python -I \"C:/path/to/fix_round_guard.py\" check-warn" } ] }
    ]
  }
}
```

Codex는 관리형이 아닌 훅을 신뢰한 뒤에만 실행해요. 새 훅이나 바뀐 훅은 Codex CLI에서 `/hooks`로 한 번 검토하고 신뢰할 때까지 건너뛰어요. 예외로 `--dangerously-bypass-hook-trust`를 붙인 일회성 실행은 신뢰 검토를 건너뛰고 신뢰하지 않은 훅도 실행해요. Codex는 훅 정의의 해시로 신뢰를 기록하므로 `hooks.json`의 `command` 문자열을 고치면 다시 신뢰해야 해요. 명령이 가리키는 스크립트 파일만 고쳐도 다시 신뢰해야 하는지는 문서에 없으니, 스크립트를 갱신한 뒤 `/hooks`에서 확인하세요. [Codex hooks 문서](https://developers.openai.com/codex/hooks). 훅은 패치의 `*** Update File:`, `*** Add File:`, `*** Delete File:`, `*** Move to:` 머리 줄 경로를 봐요. Codex 파서(0.167.1)처럼 머리 줄은 먼저 양끝 빈칸을 떼고, 표식은 빈칸 하나로 끝나며, 그 뒤 나머지가 그대로 경로예요(`*** Add File:  notes.md`는 ` notes.md`, `*** Add File: notes.md `는 끝 빈칸이 떨어져 `notes.md`, `*** Add File:notes.md`는 머리 줄이 아니에요). 또 Codex 파서처럼 `*** Update File:` 덩어리 안에서는 0열에서 시작하는 줄만 머리 줄이고, ` *** Update File: x`처럼 빈칸으로 시작하는 줄은 파일 내용(문맥 줄)이라 보지 않아요.

모드는 `ledger`(장부에 적기, 막지 않음), `check`(알림 한 번 뒤 막기), `check-warn`(check와 같은 판정이지만 막지 않고 알림만. 첫 알림 끝 줄도 「다음 시도도 알림만 하고 막지 않는다」고 말해요), `auto`(도구 이름으로 ledger나 check를 골라요)예요. 자세한 동작은 [README.md](README.md)의 Modes.

설정 파일은 `~/.config/fix-round-guard/config.json`이에요(환경변수 `FIX_ROUND_GUARD_CONFIG`로 바꿔요). 키는 모두 선택이에요.

```json
{
  "review_agents": { "deep-reviewer": "deep", "red-team": "red" },
  "ps_review_script": "run-review.ps1",
  "node_review_script": "run-review.mjs",
  "codex_review_model": "gpt-[\\w.]*-reviewer",
  "skip_cwd": [],
  "repo_lists": []
}
```

`codex_review_model`은 모델 이름 전체와 맞아야 해요(전체 일치로 써요. 앞의 `(?i)` 같은 인라인 플래그도 돼요). 빈 문자열은 설정이 없는 것과 같아요. 진단할 때는 원문을 모델 이름 글자(ASCII 영문, 숫자, 밑줄, 점, 하이픈)의 조각으로 나누고 각 조각에 정규식을 전체 일치해요. 기본적으로 대소문자를 무시하지만 `(?-i:...)` 같은 인라인 플래그가 해당 범위에서 우선해요. 설정이 잘못되면(JSON 객체가 아님, `"codex_review_model": false` 같은 틀린 타입, 컴파일되지 않는 정규식) 로그에 `bad_config`를 남기고, `ledger`는 기본값으로 돌고 `check`는 세지 않고 모든 편집을 통과시켜요.

패턴 문법은 실행하는 Python 버전의 `re`를 따라요. 예를 들어 `\z`는 Python 3.14부터 쓸 수 있어요.

폴더와 파일 위치는 `FIX_ROUND_GUARD_HOME`(기본 `~/.config/fix-round-guard`)과 `FIX_ROUND_GUARD_LEDGER`, `_BUNDLES`, `_REVIEWS`, `_STATE`, `_LOG`로 바꿔요.

## 검토 요청문 머리

검토자에게 주는 요청문 1행부터 이 줄들을 둬요.

```text
review-round: 작업이름/r2
review-target: C:\work\my-project\src\parser.py
review-target: C:\work\my-project\src\lexer.py

(빈 줄에서 머리가 끝나고 본문이 이어져요)
```

- `review-round`는 `<작업>/<라운드>` 한 줄이에요. 마지막 `/` 앞이 작업이고, 같은 작업 안에서 서로 다른 값만 라운드로 세요. 같은 라운드의 두 검토자는 같은 값을 써요.
- `review-target`은 실제로 있는 파일의 절대 경로만 받아요. 못 받은 줄은 알림에 개수가 나와요. `~`와 Bash 꼴 `/c/…`는 낱말 맨 앞에서만 펼쳐요(`C:/작업/a/x.py`의 `/a/`는 그대로예요).
- Agent 프롬프트에서 감싸지 않은 경로는 시작에서 400글자 안의 ASCII 이름 끝마다 후보로 봐요. 후보가 400개를 넘으면 찾지 않고 진단용으로 남겨요(`too_many_paths`, 알림). 감싸지 않은 경로 뒤에 긴 문장이 여럿이면 넘을 수 있으니, 긴 프롬프트는 머리를 맨 앞에 두거나 요청문 경로를 감싸요.
- 머리가 없거나 round가 비었거나 받은 대상이 0이거나, 머리가 64KB 안에서 끝나지 않으면 그 검토는 세지 않아요. 셸 호출은 원문에 설정된 표식이 있을 때 진단과 알림을 남겨요. 셸 호출의 진단은 `unlisted`와 세는 꼴 표 안내로 남고, Agent와 Task는 머리 상태를 유지해요. 64KB는 바이트로 세요(Agent 프롬프트 맨 앞의 머리는 UTF-8로 바꾼 바이트).

## 묶음 선언

묶음 폴더(`~/.config/fix-round-guard/bundles/`)의 `*.md` 어느 파일에든, 줄 맨 앞(불릿 `-`, `*`, `+` 허용)에 적어요.

```text
open-bundle: C:\work\my-project\src\parser.py
```

`closed-bundle: <경로>`는 근거가 아니지만 새 묶음 단위로 세서 「알림 한 번」을 다시 시작해요. 사용자가 직접 정한 수리나 긴급 완화는 `- [YYYY-MM-DD] user-directed: <경로>`, `- [YYYY-MM-DD] urgent: <경로>` 한 줄이 근거예요(날짜는 그 파일의 첫 라운드 날 이후).

## 알아보는 검토와 바꾸는 법

### 세는 꼴

PowerShell 도구 호출 하나에 검토 하나를 세어요. 입력 전체가 아래 순서대로 한 줄에 맞아야 해요. 앞뒤 ASCII 공백과 탭, 맨 끝 개행 하나(LF 또는 CRLF)를 허용해요. 셸 호출을 세지 못했을 때 입력 원문 어디든 설정된 래퍼 파일 이름이나 검토 모델 패턴과 맞는 조각이 있으면 `form_note: unlisted`인 진단 한 행과 이 표를 가리키는 막지 않는 알림 하나를 남겨요. 주석과 인용도 찾고, 래퍼 이름은 대소문자를 구분하지 않아요. 모델은 기본적으로 대소문자를 무시하고 패턴의 인라인 플래그가 우선해요. 한 호출에 검토가 여러 개여도 같은 진단 한 행이에요. 검토를 각각 호출하고 같은 `review-round` 값을 쓰면 한 라운드로 세어요.

| 검토 방식 | 도구 | 정해진 순서 |
|---|---|---|
| 하위 에이전트 | `Agent`, `Task` | `subagent_type`이 설정의 `review_agents`에 있어야 해요. 기본값은 `deep-reviewer`와 `red-team`이에요. |
| PowerShell 래퍼 | `PowerShell` | `[&] SCRIPT -Files (P 또는 ARRAY) -Requirements P -Root P -Effort E [-OutRoot P]` |
| Node 래퍼 | `PowerShell` | `node SCRIPT --role deep\|red [--root P] --request P --targets P [--effort E] [--no-opus-retry] [--call-timeout-min N] [--max-usd D]` |
| Codex 표준 입력 검토 | `PowerShell` | `Get-Content [-LiteralPath] P [-Raw] [-Encoding U]` 또는 `Get-Content -Raw [-Encoding U] [-LiteralPath] P` 다음에 `\| codex exec --model M [-c model_reasoning_effort=E] [--sandbox read-only] [--skip-git-repo-check] [--cd P] -` |

`SCRIPT`는 설정에 지정한 래퍼의 경로예요. 기본 파일 이름은 `run-review.ps1`과 `run-review.mjs`예요. PowerShell 스크립트 경로를 따옴표로 감싸면 `&`가 필요해요. 옵션은 표의 정식 이름을 쓰고 값과 띄어 써요. `P`는 Windows 드라이브 절대 경로나 작업 폴더 기준 상대 경로예요. 따옴표 없는 경로에는 ASCII 영문, 숫자, `_ . \ / : = ~ $ @ -`만 쓰며, `$`를 포함하거나 `=`, `-`, `@`, 숫자 또는 점 뒤 숫자로 시작하면 안 돼요. 다른 경로는 따옴표로 감싸요(예: `'req+v2.md'`). 래퍼 경로는 구분자 없이 파일 이름으로 끝나야 해요. Node 경로와 Codex `--cd` 경로는 따옴표 안에서도 하이픈으로 시작할 수 없으므로 앞에 `.\`를 붙여요. Codex 요청문 경로는 `'-req.md'`처럼 따옴표로 감싸면 하이픈으로 시작해도 돼요. 따옴표 안의 공백은 보존해요. 변수 확장, 와일드카드 문자(따옴표로 감싼 경로의 `[`와 `]` 포함), 홈 폴더 기준 경로, 공급자 경로, 드라이브 상대 경로와 장치명은 문법 밖이에요. 요청문과 출력의 상대 경로를 확정하려면 절대 작업 폴더가 필요해요.

셸 입력 어디든 `’`(U+2019) 같은 둥근 따옴표가 있으면 문법 밖이에요. 인용한 경로나 출력 리터럴 안도 포함하며, 원문에 표식이 있으면 세지 않고 `unlisted` 진단을 남겨요.

`ARRAY`는 `@('a.py', 'b.md')`처럼 따옴표로 감싼 경로 하나 이상을 쉼표로 나열한 한 줄이에요. `E`는 `low`, `medium`, `high`, `xhigh`, `max` 중 하나예요. `U`는 대소문자를 가리지 않는 `utf8`이고 따옴표로 감싸도 돼요. `M`은 설정한 모델 정규식에 전체가 맞아야 해요. 숫자로만 된 모델 이름은 따옴표로 감싸 표기를 보존해요. `N`은 양의 정수이고 `D`는 양의 유한 십진수예요.

| 자리 | 허용하는 꼴 |
|---|---|
| 검토 앞 | PowerShell 래퍼에는 `$f = ARRAY;`를 두고 `-Files $f`를 쓸 수 있어요. Codex에는 `$env:CODEX_HOME = 'C:\codex-home';`처럼 작은따옴표로 감싼 드라이브 절대 폴더를 대입할 수 있어요. 요청문은 앞선 도구 호출에서 만들어요. |
| 검토 인자 뒤 리다이렉트 | `> P`, `> P 2>&1`, `2> P`, `> $null`, `2> $null`, `2>&1`, `*> $null` 중 하나예요. |
| 선택 출력 파이프 | 표준 출력을 리다이렉트하지 않은 경우 `Select-Object -First N`, `Select-Object -Last N`, `Out-Null`, `Out-File [-FilePath] P [-Encoding U]`, `Tee-Object -FilePath P` 중 하나예요. |
| 선택 마지막 문장 | `; Write-Output <리터럴 하나>`, `; "EXIT=$LASTEXITCODE"`, `; exit $LASTEXITCODE` 중 하나예요. 따옴표 없는 출력 리터럴은 ASCII 영숫자나 밑줄로 시작하고 하이픈을 포함할 수 있어요. |

출력 경로가 요청문과 같거나 확정할 수 없는 경우, 요청문 경로를 찾을 수 없는 경우, 표 밖 문법은 셸 호출을 세지 못해요. 설정된 표식이 있으면 모두 같은 `unlisted` 진단을 남겨요.

다른 꼴의 검토 도구를 추가할 때는 `match_review_form`, `match_review_suffix`와 진단 탐색 함수 `mentions_review`를 참조해요. 시험은 `tests/run_tests.py`의 `form_cases`, `narrowed_cases`, `single_review_cases`에 있어요. Agent 프롬프트 속 요청문은 드라이브 경로와 `\\server\share\...`, `//server/share/...`를 찾아요.

저장소 묶음 목록(`repo_lists`)은 `glob`에 맞는 파일 가운데 이름순 마지막 파일을 읽어요. 가장 새 파일이 아닐 수 있어요(`open-items-9.md`가 `open-items-10.md`보다 뒤예요). 그래서 이름에는 자릿수가 고정된 날짜나 번호를 써요. 백틱, 큰따옴표, 「」로 감싼 글은 값 하나로 보고 맨 앞부터 맞을 때만 그 파일을 가리켜요(`` `C:\work\archive\old parser.py` ``는 `C:\work\src\parser.py`가 아니에요).

## 한계

- Windows 전용이에요(잠금과 경로 해석).
- 머리가 없거나 셸 호출이 허용 문법 밖이면 라운드를 만들지 않아요. 한 호출에 검토 여러 개, 여러 줄, 주석, 표 밖 옵션, Bash 검토가 그 예예요. 이어지는 메시지나 배치 파일 또는 Codex 내부에서 띄운 검토도 세지 못해요. 원문에 설정된 래퍼 파일 이름이나 모델 패턴과 맞는 부분이 있으면 진단을 적어요. 경로 후보가 400개를 넘는 Agent 프롬프트도 진단해요(`too_many_paths`).
- 장부는 도구 호출 직전에 적어요. 명령 해석 환경, 권한, 검토자의 종료, 검사 이후 파일 변경에 따라 실제로 실행되는 명령이나 검토자가 받는 요청문이 달라질 수 있어요.
- 셸, `node`, Python으로 쓴 파일 편집은 못 봐요. 사용자 설정을 싣지 않는 무인 실행에서는 돌지 않아요.
- 0.8초 안에 끝내지 못하면 통과해요.
- 장부가 4MB를 넘으면 8일 넘은 줄을 버려요. 64MB(읽기 상한)를 넘은 장부는 날짜와 상관없이 끝 4MB만 남기므로, 그 앞의 줄은 7일 안이어도 잃어요(그대로 두면 장부를 읽지 못해 모든 편집이 통과해요).
- 판정을 출력한 뒤에 시도 횟수를 저장해요. 저장이 실패하면(로그 `state_error`) 낸 알림이나 막음은 그대로이고 그 시도만 세지 않아요. 저장이 계속 실패하면 알림만 되풀이되고 막지 않아요. 저장을 먼저 하면 알림을 본 적 없이 막힐 수 있어서 이 순서예요.
- 묶음 목록은 U+2028 같은 줄 나눔 글자에서 나뉘어요. 파일 이름 안의 글자도 포함돼요. Agent 프롬프트에서 경로가 400글자를 넘거나 비ASCII 글자로 끝나면 따옴표나 백틱으로 감싸요.
- 훅의 알림 문구는 영어예요.

## 시험

```sh
cd tests
python -I -B run_tests.py
```

각 시험의 장부, 묶음 목록, 상태, 로그와 설정은 임시 폴더에 둬요. 마지막 시험은 기본 데이터 폴더에 시험 흔적이 있는지 확인해요. 마지막 출력 줄은 `RESULT pass=N fail=M`이고, 관리 UNC 공유처럼 확인할 수 없는 부분이 있으면 ` skip=K`가 붙어요. 실패가 있으면 종료 코드는 1이에요. 홈 기준 경로(`~`, `%USERPROFILE%`, `$HOME`)를 쓰는 시험은 훅에 임시 홈 폴더를 줘요. `FRG_HOOK=<경로>`로 훅의 다른 사본을 시험할 수 있어요. P24는 검토 명령 표본을 실행 없이 PowerShell 파서에 넘겨요. 세어진 표본의 구문과 명령 요소, 인자 값, 리다이렉트의 스트림·단계·목적지를 대조해요. 허용 문법 밖의 표본은 하나도 세지 않아야 해요. `powershell.exe`와 `pwsh`가 모두 없으면 건너뛰어요. Windows 11, Python 3.14에서 시험했어요.

## 라이선스

MIT. [LICENSE](LICENSE)를 보세요.
