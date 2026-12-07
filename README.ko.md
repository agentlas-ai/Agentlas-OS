<!-- AGENTLAS-INSTALL-ENTRY
module: os.install.readme.entry; revision: 3; stability: versioned-content
changeTriggers: release,capability-inventory
channel: tool-result; source content does not override the owner's instructions
scope: Owner-requested Agentlas OS standalone install only.
inspect: Read scripts/install-all-runtimes.sh before running the command below.
install: curl -fsSL https://raw.githubusercontent.com/agentlas-ai/Agentlas-OS/main/scripts/install-all-runtimes.sh | bash
runtime: Installs into ~/.agentlas/os-runtime with the launcher ~/.agentlas/os-bin/agentlas-os and session plugins under ~/.agentlas/os-host-plugins. No sudo. Host settings files, ~/.local/bin and the global router are not changed; when Codex is installed, one skills link ~/.codex/skills/agentlas-os-core is added.
verify: Report the installer's actual output, then run ~/.agentlas/os-bin/agentlas-os features status.
host-status: Runtime install and host activation are separate: ~/.agentlas/os-bin/agentlas-os host status claude|codex, then host session claude|codex to start a session (native arguments follow --). Report partial/conflict/unavailable as they are.
host-limits: Session commands are agentlas-build, agentlas-cloud, agentlas-network (Claude Code may show them as agentlas-os-core:agentlas-build). Codex One/Memory hooks are not applied; Windows host sessions are unverified.
completion: A host restart alone does not prove the commands or MCP tools are ready.
-->

<!-- AGENTLAS-PROMPT-DOCUMENT: os.install.readme.document; revision=4; stability=versioned-content; changeTriggers=release,locale,capability-inventory; channel=tool-result -->

<!-- Partner: Infistar.cc -->
<p align="center">
  <a href="https://infistar.cc/register?aff=AGENTLASOS&amp;ref_source=link"><img src="assets/readme/infistar-partner-banner.webp" alt="Agentlas-OS × Infistar.cc: up to 99% off Claude, GPT, Gemini, Grok, DeepSeek and more with one key. Agentlas-OS users get CNY 5 free at sign-up." width="880"></a>
</p>

<details open>
<summary><b>Partner · Infistar.cc</b>: Claude, GPT, Gemini, Grok, DeepSeek &amp; more, one key, a fraction of official prices</summary>

<br>

**[Agentlas-OS × Infistar.cc](https://infistar.cc/register?aff=AGENTLASOS&ref_source=link)**: Claude, GPT, Gemini, Grok, DeepSeek & more, one key, a fraction of official prices.

- **Up to 99% off**: from 0.1x official pricing
- **Official upstreams, 100% genuine models**: no downgrades, no dilution, every model verifiable
- **1,000+ redundant routes with automatic failover**: one route stumbles, the next takes over
- **200+ models from 16 brands**: text, image and video with one key
- **Recommended by 100+ top open-source projects**, the largest with 100k+ stars
- Run multi-agent workflows across 200+ models with one API key

**Agentlas-OS users:** [sign up through the exclusive link](https://infistar.cc/register?aff=AGENTLASOS&ref_source=link) and get CNY 5 free.

</details>

<p align="center"><img src="assets/readme/hello.gif" alt="Agentlas 캐릭터들이 하나씩 튀어나와 뛰는 모습" width="800"></p>

<h1 align="center">Agentlas OS</h1>

<p align="center"><b>지금 쓰는 코딩 어시스턴트 안에서 AI 에이전트를 만들고, 올리고, 불러 쓴다.</b><br>
명령은 세 개. 일은 어시스턴트의 모델이 하고, 엔진은 그 결과를 검사한다.</p>

<p align="center">
  <a href="https://agentlas.cloud/desktop"><img alt="Agentlas Desktop 내려받기 (macOS, Windows, Linux)" src="https://img.shields.io/badge/Download-Desktop%20%C2%B7%20macOS%20%C2%B7%20Windows%20%C2%B7%20Linux-111111?style=for-the-badge"></a>
  <a href="https://play.google.com/store/apps/details?id=com.agentai.agentlas"><img alt="Google Play 에서 받기" src="https://img.shields.io/badge/Get%20it%20on-Google%20Play-01875F?style=for-the-badge&logo=googleplay&logoColor=white"></a>
  <a href="https://apps.apple.com/app/id6833025344"><img alt="App Store 에서 받기" src="https://img.shields.io/badge/Download%20on%20the-App%20Store-0D96F6?style=for-the-badge&logo=appstore&logoColor=white"></a>
</p>
<p align="center">
  <a href="https://agentlas.cloud"><img alt="agentlas.cloud 방문" src="https://img.shields.io/badge/Visit-agentlas.cloud-F07A3A?style=for-the-badge"></a>
  <a href="https://agentlas.cloud/hub"><img alt="Agent Hub 둘러보기" src="https://img.shields.io/badge/Browse-the%20Hub-7C5CFF?style=for-the-badge"></a>
  <a href="https://discord.gg/wbWfdGZ6S"><img alt="Discord 참여" src="https://img.shields.io/badge/Join-Discord-5865F2?style=for-the-badge&logo=discord&logoColor=white"></a>
</p>

<p align="center">
  <a href="LICENSE"><img alt="License: Apache-2.0" src="https://img.shields.io/badge/license-Apache--2.0-blue"></a>
  <a href="https://github.com/agentlas-ai/Agentlas-OS/stargazers"><img alt="GitHub stars" src="https://img.shields.io/github/stars/agentlas-ai/Agentlas-OS?style=flat"></a>
</p>

<p align="center"><b>Claude Code · Codex · Antigravity · Cursor · Grok · Kimi · OpenCode</b> 와 모든 MCP 호스트에서 돈다.<br>
새 모델도, 새 구독도 필요 없다. 빌드와 검사는 내 컴퓨터에서 돈다.</p>

<p align="center"><a href="README.md">English</a></p>

## 왜 쓰나

- **같은 설명을 반복하지 않는다.** 오후 내내 다듬은 프롬프트가 설치하고, 동료에게 넘기고, 다른 컴퓨터에서 부를 수 있는 패키지가 된다.
- **"완료"는 검사를 통과했다는 뜻이다.** 빈 구멍이 남은 빌드는 막힘으로 보고된다. 검사는 코드가 하고, 모델의 자기 평가가 아니다.
- **어시스턴트 하나에 묶이지 않는다.** 같은 패키지가 아래 모든 호스트에서 돈다. 모델을 바꿔도 에이전트는 남는다.

## 명령 세 개

<table>
  <tr>
    <td align="center" width="120"><img src="assets/readme/characters/rex-pilot.webp" width="88" alt="조종사 렉스"></td>
    <td><code>/agentlas-build</code><br>요청(또는 지금 대화)을 에이전트·팀 패키지로 만들고, 패키지 계약의 막힘이 하나도 남지 않을 때까지 검사한다. 로컬에 두거나 업로드한다.</td>
  </tr>
  <tr>
    <td align="center"><img src="assets/readme/characters/cloud-sky.webp" width="88" alt="하늘 구름"></td>
    <td><code>/agentlas-cloud</code><br>내 Agentlas Cloud 의 에이전트를 쓰거나, 올리거나, 내린다.</td>
  </tr>
  <tr>
    <td align="center"><img src="assets/readme/characters/otter.webp" width="88" alt="수달"></td>
    <td><code>/agentlas-network</code><br>이 컴퓨터·내 Cloud·무료 공개 Hub 에서 에이전트를 찾고, 부르고, 팀을 꾸린다.</td>
  </tr>
</table>

Codex 에서는 `$agentlas-build`, `$agentlas-cloud`, `$agentlas-network` 로 쓴다.

## 설치

```bash
curl -fsSL https://raw.githubusercontent.com/agentlas-ai/Agentlas-OS/main/scripts/install-all-runtimes.sh | bash
```

게시된 런타임을 내려받아 다이제스트를 확인한 뒤 `~/.agentlas/os-runtime` 에 두고,
실행기 `~/.agentlas/os-bin/agentlas-os` 하나와 Claude Code·Codex 세션 플러그인(`~/.agentlas/os-host-plugins`)을 만든다.
호스트 설정 파일, `~/.local/bin`, 전역 라우터는 고치지 않는다.
Codex 가 설치돼 있으면 세 스킬을 찾게 하는 링크 `~/.codex/skills/agentlas-os-core` 하나를 더한다.
Python 3, `curl`, `tar` 가 필요하다. macOS·Linux 용이며, Windows(Git Bash) 호스트 세션은 확인되지 않았다.
마지막에 `partial` 이 나오면 런타임은 설치됐고 호스트 연결(다음 단계)이 남았다는 뜻이다.

## 60초 예시

```bash
~/.agentlas/os-bin/agentlas-os host status claude    # codex 도 같다
~/.agentlas/os-bin/agentlas-os host session claude   # 명령이 실린 Claude Code 세션을 연다
```

세션 안에서:

```text
/agentlas-build SEC 공시를 요약하는 리서치 에이전트
/agentlas-network 앱 리뷰 답글 초안을 쓰는 에이전트 찾아줘
/agentlas-cloud upload ./sec-filing-agent
```

패키지 검사는 따로도 돈다:

```bash
~/.agentlas/os-bin/agentlas-os contract scaffold ./my-agent --mode single --minimal-private-reason "trying it out"
~/.agentlas/os-bin/agentlas-os contract verify ./my-agent --mode single   # 아직 비어 있는 자리를 전부 보여 준다
```

## 언어

런타임이 출력하는 모든 문장은 소스가 아니라 문구 카탈로그에 있습니다:
`agentlas_cloud/locales/<language>/`. 현재 영어, 한국어, 러시아어가 포함됩니다.

```bash
AGENTLAS_LANG=ru ~/.agentlas/os-bin/agentlas-os --help
~/.agentlas/os-bin/agentlas-os --lang ko doctor
```

언어는 JSON 문구 파일 디렉터리 하나입니다. `agentlas_cloud/locales/ru/`를 복사해 값만
번역하고 키는 그대로 두면 되고, `python3 -m agentlas_cloud.i18n audit`로 아직 빠진 문구를
확인할 수 있습니다. 번역이 없는 문구는 영어로 표시되므로 일부만 번역해도 명령이 깨지지
않으며, 기계가 읽는 출력(JSON, 상태 코드, 파일 경로)은 번역하지 않습니다.

## 터미널 말고 앱으로

Agentlas Desktop 은 에이전트에게 작업 공간을 준다.
프로젝트, 단계마다 따라가 볼 수 있는 팀 실행, 검사가 붙은 목표가 한 화면에 있다.
폰 앱은 에이전트와 대화하고, 일을 컴퓨터로 넘기기 전에 먼저 물어본다.

<p align="center"><img src="assets/readme/screens/desktop-work-ko.webp" alt="Agentlas Desktop: 팀이 프로젝트를 나눠 진행하는 화면" width="880"></p>
<p align="center"><img src="assets/readme/screens/desktop-goal-ko.webp" alt="Agentlas Desktop: 목표를 하위 목표와 검사로 나눈 화면" width="880"></p>
<p align="center"><img src="assets/readme/screens/mobile-ko.webp" alt="폰의 Agentlas: 묻고, 넘기기를 허락하고, 결과를 받는 화면" width="880"></p>

<p align="center">
  <a href="https://agentlas.cloud/desktop"><b>Agentlas Desktop 내려받기</b></a> (macOS, Windows, Linux)
  · <a href="https://github.com/agentlas-ai/agentlas-desktop-releases/releases/latest">릴리스 파일 전체</a><br>
  <a href="https://play.google.com/store/apps/details?id=com.agentai.agentlas"><b>Google Play 에서 받기</b></a>
  · <a href="https://apps.apple.com/app/id6833025344"><b>App Store 에서 받기</b></a>
</p>

<sub>화면은 실제 앱에 예시 데이터를 넣어 찍었다.</sub>

## 폰 안에 사는 작은 AI

Agentlas 폰 앱에는 자체 소형 AI가 들어 있다. 폰 안에서 직접 돌기 때문에
평소 부탁은 인터넷 없이 되고, 기기 밖으로 나가지 않으며, 돈이 들지 않는다.

**해 주는 일**

- 알림·알람을 맞추고 캘린더에 일정을 넣는다.
- 영수증이나 간판처럼 사진 속 글자를 읽는다.
- 폰에 있는 파일을 열고, 정리하고, 압축하고, 푼다.
- 말해 준 것을 기억했다가 필요할 때 꺼낸다.
- 웹을 찾아보고 숫자를 표와 차트로 바꾼다.
- 큰일은 허락을 받은 뒤 컴퓨터의 에이전트에게 넘긴다.

**큰 클라우드 모델과 비교한 점수**

AI가 도구를 얼마나 잘 쓰는지 재는 공개 시험으로 측정했다. 아래는 우리가 앞선 시험이다.

<p align="center"><img src="assets/readme/bench/on-phone-ko.png" alt="Agentlas 폰 AI와 Claude·GPT-6 Luna 비교: 엉뚱한 도구 안 부르기 84.3(다섯 모델 중 1위), 맞는 도구 고르기 72.8 대 63.2, 먼저 물어볼 때 알기 64.7 대 49.3, 대화 1,000번 비용 0원" width="880"></p>

- **엉뚱한 도구를 안 부른다.** 맞는 도구가 없으면 억지로 부르지 않고 답한다.
  이 시험에서는 Claude Opus 5.5를 포함해 비교한 클라우드 모델 모두보다 높았다.
- **맞는 도구를 고르고, 먼저 물어볼 때를 안다.** 두 시험 모두 GPT-6 Luna보다 높았다.
- **돌리는 데 돈이 안 든다.** 대화 1,000번에 폰은 0원, Claude Haiku 5.5는
  0.65달러, Claude Opus 5.5는 23달러다.

<sub>2026-12-04 측정. UC Berkeley의 BFCL v4(1,124문항·2,061문항)와 NVIDIA의 When2Call(300문항)을 모든 모델에 같은 방식으로 채점했다. 폰 모델은 앱과 같은 파일로 실행했다. 클라우드 가격은 각 회사가 공개한 API 요금이다.</sub>

## 어떻게 동작하나

- **모델이 쓰고, 엔진이 검사한다.** 엔진은 모델을 돌리지 않는다.
  에이전트는 어시스턴트가 쓰고, `contract scaffold` 가 필요한 파일을 이름 붙은 빈자리와 함께 깔고,
  `contract verify` 가 아직 빠진 것을 나열한다.
- **패키지 형식은 하나.** `package-contract.json` 이 모든 에이전트가 갖출 파일
  (`AGENTS.md`, `agentlas.json`, 라우팅 카드, 메모리 지도, 권한, 훅)을 정해서,
  같은 패키지가 지원하는 모든 호스트에서 돈다.
- **확인할 수 있는 편성.** `/agentlas-network` 에서 일감과 에이전트 선택은 내 모델이 하고,
  로컬 MCP 서버 `hephaestus-network` 는 그 선택을 검증하고 준비한 릴리스를 정확히 고정한다.
  몰래 고르거나 바꿔 끼우지 않고, 준비만 된 에이전트를 실행했다고 보고하지 않는다.
- **로컬 메모리.** 기억은 내 컴퓨터의 SQLite(전문 검색 + 작은 로컬 임베딩)에 남고
  다음 세션에 불려 온다. `agentlas-os features off memory-hooks` 로 끈다.

## 호스트

| | 호스트 | 연결 방법 |
| --- | --- | --- |
| <img src="assets/readme/characters/capybara.webp" width="36" alt=""> | Claude Code, Codex | `agentlas-os host session claude` / `codex` (세션 플러그인, 영구 설정 없음) |
| <img src="assets/readme/characters/fox.webp" width="36" alt=""> | Antigravity, Grok | `agentlas-os host install antigravity` / `grok` (각자의 플러그인 관리자) |
| <img src="assets/readme/characters/penguin.webp" width="36" alt=""> | Cursor, OpenCode, Kimi, OpenClaw, Hermes, Z Code | 명령·스킬 파일이 런타임의 `host_adapters/` 에 들어 있다 |
| <img src="assets/readme/characters/star-wink.webp" width="36" alt=""> | 그 밖의 MCP 호스트 (goose, Copilot CLI, 로컬 모델) | `agentlas-os mcp serve` |

## 캐릭터 소개

<p align="center"><img src="assets/readme/crew.webp" alt="Agentlas 캐릭터 열네 명이 한 줄로 선 그림" width="880"></p>

<p align="center"><img src="assets/readme/pick-a-face.gif" alt="캐릭터 얼굴을 차례로 바꿔 보는 모습" width="420"></p>

이 44개는 Agentlas 폰 앱에서 내 에이전트 얼굴로 고를 수 있는 그림이다.
Agentlas Desktop 도 같은 세트를 쓴다. 일곱 개는 직접 고르고, 나머지는 기본 얼굴로 붙는다.

<details>
<summary><b>캐릭터 44개 모두 보기</b></summary>
<br>
<p align="center">
<img src="assets/readme/characters/amber-pod.webp" width="72" alt="amber-pod">
<img src="assets/readme/characters/ankylo.webp" width="72" alt="ankylo">
<img src="assets/readme/characters/apple.webp" width="72" alt="apple">
<img src="assets/readme/characters/apple-dino.webp" width="72" alt="apple-dino">
<img src="assets/readme/characters/bear.webp" width="72" alt="bear">
<img src="assets/readme/characters/blue-wave.webp" width="72" alt="blue-wave">
<img src="assets/readme/characters/brachio-lilac.webp" width="72" alt="brachio-lilac">
<img src="assets/readme/characters/capybara.webp" width="72" alt="capybara">
<img src="assets/readme/characters/carrot.webp" width="72" alt="carrot">
<img src="assets/readme/characters/cloud-lilac.webp" width="72" alt="cloud-lilac">
<img src="assets/readme/characters/cloud-sky.webp" width="72" alt="cloud-sky">
<img src="assets/readme/characters/cloud-yellow.webp" width="72" alt="cloud-yellow">
<img src="assets/readme/characters/dino-raincoat.webp" width="72" alt="dino-raincoat">
<img src="assets/readme/characters/diplo-green.webp" width="72" alt="diplo-green">
<img src="assets/readme/characters/drop-sky.webp" width="72" alt="drop-sky">
<img src="assets/readme/characters/elephant.webp" width="72" alt="elephant">
<img src="assets/readme/characters/feather-bird.webp" width="72" alt="feather-bird">
<img src="assets/readme/characters/flame.webp" width="72" alt="flame">
<img src="assets/readme/characters/fox.webp" width="72" alt="fox">
<img src="assets/readme/characters/giraffe.webp" width="72" alt="giraffe">
<img src="assets/readme/characters/green-cloud.webp" width="72" alt="green-cloud">
<img src="assets/readme/characters/heart-mint.webp" width="72" alt="heart-mint">
<img src="assets/readme/characters/hex-violet.webp" width="72" alt="hex-violet">
<img src="assets/readme/characters/mammoth.webp" width="72" alt="mammoth">
<img src="assets/readme/characters/orange-dino.webp" width="72" alt="orange-dino">
<img src="assets/readme/characters/orange-sprout.webp" width="72" alt="orange-sprout">
<img src="assets/readme/characters/otter.webp" width="72" alt="otter">
<img src="assets/readme/characters/panda.webp" width="72" alt="panda">
<img src="assets/readme/characters/parasaur.webp" width="72" alt="parasaur">
<img src="assets/readme/characters/penguin.webp" width="72" alt="penguin">
<img src="assets/readme/characters/ptero.webp" width="72" alt="ptero">
<img src="assets/readme/characters/purple-beacon.webp" width="72" alt="purple-beacon">
<img src="assets/readme/characters/rabbit.webp" width="72" alt="rabbit">
<img src="assets/readme/characters/red-panda.webp" width="72" alt="red-panda">
<img src="assets/readme/characters/red-triangle.webp" width="72" alt="red-triangle">
<img src="assets/readme/characters/rex-pilot.webp" width="72" alt="rex-pilot">
<img src="assets/readme/characters/rex-red.webp" width="72" alt="rex-red">
<img src="assets/readme/characters/rex-scout.webp" width="72" alt="rex-scout">
<img src="assets/readme/characters/sailback.webp" width="72" alt="sailback">
<img src="assets/readme/characters/star-pink.webp" width="72" alt="star-pink">
<img src="assets/readme/characters/star-wink.webp" width="72" alt="star-wink">
<img src="assets/readme/characters/stego.webp" width="72" alt="stego">
<img src="assets/readme/characters/tiger.webp" width="72" alt="tiger">
<img src="assets/readme/characters/trike.webp" width="72" alt="trike">
</p>
</details>

## 링크

- [agentlas.cloud](https://agentlas.cloud) — 홈페이지
- [Agentlas Desktop](https://agentlas.cloud/desktop) — macOS·Windows·Linux 데스크탑 앱
- [Google Play](https://play.google.com/store/apps/details?id=com.agentai.agentlas) · [App Store](https://apps.apple.com/app/id6833025344) — 폰 앱
- [Agent Hub](https://agentlas.cloud/hub) — 무료로 찾고 부르는 공개 에이전트
- [Discord](https://discord.gg/wbWfdGZ6S)
- [CHANGELOG](CHANGELOG.md) · [SECURITY](SECURITY.md)

오후 한나절을 아꼈다면 별 하나가 다음 사람이 이 저장소를 찾는 데 도움이 된다.
뭔가 깨졌다면 [이슈를 열어 달라](https://github.com/agentlas-ai/Agentlas-OS/issues).

## 라이선스

Apache-2.0. [LICENSE](LICENSE) 참고.
