# Changelog

Numbers here are copied from [`evals/RESULTS.md`](evals/RESULTS.md), which stays
the single source; each entry names its section. How the project got to 0.1.0 is
told in [`evals/HISTORY.md`](evals/HISTORY.md).

## Unreleased

### Changed

- **One written sentence on top of the picked answers, and only when three readers let it through.**
  `Qwen4-35B-A3B` replaces the 9B. It picks the situations and the deciding articles and writes one
  sentence that answers the question; three strict readers, each in a fresh context with the full articles, look for a
  fault in it, and unless they are sure enough it is not shown. On 78 unseen questions, judged blind beside the page before:
  clear and without a fault 14 -> 36, wrong article content 9 -> 2, no answer to what was asked 6 -> 4,
  something the wrong way round 12 -> 12 (RESULTS §18; stricter judges than those of §17 below).
- 1,228 more situations, 7,592 in all, from questions people really asked, and 19 more laws whose text can be opened.
- **The model no longer writes the whole answer, it picks it** (the step before the one above). 6,364 situations have an answer
  and two next steps written beforehand and compared with the statutes three times. For a
  question the model gets the nearest ones and answers with numbers; the page shows those
  word for word, each under the situation it was written for. On 50 unseen questions, judged blind,
  answers with something the wrong way round went from 29 to 0 and wrong article content from 14 to 0. On 146 unseen
  questions in all: 1 and 0; 24 got no answer to what was asked (RESULTS §17).
- **Dates of amended articles, read again at the official site on 2026-12-30.** 道交§35 shows 2026-12-31 once its
  paragraphs 6 and 15 are in force (the rest since 2026-10-31); §92-2 shows its own date; 性別平等工作法§16-1 and §23-1,
  new on 2027-01-01, open from that day; articles of 民法, 個人資料保護法 and 道交條例 whose start is not set yet say so.
- **The one-line explanation of an amended article changes with it.** Ten were wrong now or soon (`bank_updates_v1.json`):
  道交§35 still named the fine before 2026-10-31. Each new line shows from the day its text takes effect.
- Three labour rules amended on 2026-12-23 (性別平等工作法施行細則, 就業保險法施行細則, 育嬰留職停薪實施辦法) show their
  new text from 2027-01-01; the leave answers name the new 60 days for paternity leave.
- Without GPU time the page shows the three nearest situations and says that no AI chose them.
- **The public page works from its first moment.** It is one file now (`web/index.html`)
  instead of Gradio's page of about 130 scripts, whose buttons did nothing until all of
  them had arrived. Measured as a visitor from
  a US runner with 180 ms added to every request: the first press was always lost and a
  tab opened after 1.8 to 2.4 s; now the first press works and a tab is open after 0.4 s.
- The page keeps the case, not the server: a restart of the Space loses nobody's question.
- With a local Ollama model or the ChatGPT mode the page works as before.

## 0.4.0 — 2026-12-23

### Changed

- **The public page answers at once.** One message, no interview:
  1. 352 everyday questions have an answer written beforehand, checked against the
     articles and dated. It is shown when the question is the same; a near one is
     offered as a button.
  2. Any other question gets the ten nearest articles of 270 laws, each with one plain
     sentence. This needs no model, so it is there however many questions were asked.
  3. The model then writes a short answer from those articles, streamed. Its citations
     are checked when it is done and a sentence that fails is removed.
- **A stronger model writes it**: `Qwen/Qwen3.5-9B` instead of Qwen2.5-7B. It first settles
  who is who, which article decides and which exception applies, out of sight, and then
  answers. On 20 unseen questions it was better than the page before in 18 (RESULTS §16). If it cannot be
  loaded, the Space uses the 7B.
- Optional and off: with the owner's `OPENROUTER_API_KEY` a free outside model writes the
  answer and the own one is the backup. It was better in 19 of 21 blind comparisons; the
  page then says that the question leaves the site.
- When a visitor's GPU time is used up, the page says whose limit it is and keeps
  everything else. One written answer now reserves 40 s instead of 60, so two or three
  fit into a day without an account, not one.
- A question that mentions suicide or self-harm gets the 1925 helpline above the answer, set
  in code and not left to the model.
- Visitors are answered side by side, up to twenty. Before, the second one waited until the
  first one's answer was complete.
- **Search in everyday words** (`retrieval/bank.py`): a governing article among the first
  ten for 86 of 95 unseen real questions, 63 before (RESULTS §16). The 法規檢索 tab uses
  it when no date is given; with a date it still searches the 18 laws whose earlier
  versions are kept.
- With a local Ollama model or the ChatGPT mode the page works as before.

### Added

- **合法節稅 tab** (`legal_agent/tax/`). A typed description of a household goes
  in; the lawful ways to pay less come out, ranked by the amount each saves in
  that household, with who may use it, the papers, the date, the article quoted
  word for word with its link, and where avoidance begins (納稅者權利保護法§7;
  稅捐稽徵法§12-1, the older rule, has been repealed). No model is involved.
  - **What it computes:** 綜合所得稅 over the five ways a couple may file, both
    dividend methods, standard or itemised, and every allocation of parents among
    brothers and sisters; the basic-living difference; 最低稅負 with 海外所得;
    贈與稅 and 遺產稅; 房地合一; 營業稅 thresholds; sole trader against company.
  - **Where the figures come from:** the ministry's notices for income year 115
    (filed May 2027) and for estates and gifts from 116/1/1, linked in
    `tax/params.py`. Expense standards for freelancers and landlords are still
    those of 114, because the ministry publishes 115's early in 2027.
  - **Tests:** the ministry's worked examples (`tests/test_tax_official.py`), and
    typed sentences with the choice they should lead to
    (`tests/test_tax_advice.py`).
  - **Not covered:** clinics and pharmacies, homes under the pre-2016 system,
    and the land-value increment, which the page says it leaves out.
- The 15 tax statutes are a separate corpus (`tax_laws_v1.json`, 44 articles from
  the official download), so the counts for the civil-law corpus do not change.

### Fixed

What an outside reviewer found on the live page (2026-12-25):

- **Foreign money is never read as New Taiwan dollars.** 「US$1,500」 was computed as
  1,500 元. The tax tab and the court-fee estimate now name the foreign amount, ask for
  it in New Taiwan dollars and compute nothing from it (`legal_agent/currency.py`); there is
  no exchange rate in the program. 「US$1,500(約 48,000 元)」 uses the 48,000.
- **Without the model no card is given as the answer.** Distance finds the subject and not
  the side: 「買票被騙」 got the fine for reselling tickets. Near cards are now offered
  closed, by their situation; when none is near the page says so. Someone cheated
  out of money reads 165 and the police first.
- Three prepared answers were shown to the other side (the dog's owner, the landlord who
  keeps the deposit, the employer); each has that question as a look-alike now.
- The page says under the answer that about one question in six gets nothing to the point.

What the first outside user found (RESULTS §15):

- **Superseded law is flagged, not confirmed.** `verify` and the main answer read
  the text the corpus was built with, so an old 酒駕 fine passed and the new one was
  flagged. Both now use the amended text from the day it applies, and the reason
  names the date.
- **A quotation inside 「」 is compared word for word.** 「不得逾二個月」 quoted as
  「得逾二個月」 used to pass.
- **Drunk-driving questions find 道交§35 and 刑法§185-3**, not the articles on lost
  property; so do questions about driving on drugs. 特休 finds 勞基§38.
- Periods that are not the reader's deadline (an insurer's, an employer's, a revoked
  licence's) are no longer shown as one.
- 「請幫我分析」 gives the analysis at once and is not recorded as a fact of the case.
- 「我騎車被汽車撞到」 is a traffic case, and the steps mention 強制險.
- With no model, the page no longer points at a 實務見解 list that is not there.
- The README says what `as_of` can and cannot do, counts 22 planted kinds instead of
  24 rows, and installs in a virtual environment. `.[dev,demo]` is what the tests need.
- **The shipped judgments no longer name anyone.** The names of 19 people, two of
  them children, and one street address stood in the 主文 of 20 judgments. They
  read ○○ now; awards, citations and outcomes are unchanged in all 435. A
  harvest now withholds the 主文 when it names someone in these places.
- **A residence question is refused, not answered from 民法.** 「離婚後居留證會不會
  被取消」 graded 「充分」 on the divorce articles. 入出國及移民法 is now one of the
  laws the coverage gate knows it lacks, and the page names it.
- On a phone the row of tabs made the page wider than the screen; it now fits 360 px.
- A tax question typed into the main tab is still refused there, and now points to
  the 合法節稅 tab.

## 0.3.0 — 2026-10-22

The action ladder now says what suing would cost. It works the court track and
the 裁判費 out from the amount the user typed, quoting 民事訴訟法 word for word.
With no amount, it asks instead of guessing (RESULTS §13).

### Added

- **民事訴訟法 and 鄉鎮市調解條例** (`moj_procedure_v1_proposal.json`, 837
  articles from the official `ChLaw.xml`). The corpus goes from 2,921 to
  **3,758** articles in force, and from 16 to 18 statutes. `moj_xml` reads the
  download's new English-tag schema as well as the old one.
- **The litigation rung, priced** (`solution._litigation_rung`).
  - **Track:** 小額 up to 十萬 (§436-8), 簡易 up to 五十萬 (§427), otherwise
    通常. A 道路交通事故 claim is 簡易 at any amount.
  - **Fee:** from the §77-13 brackets, with the §77-27 surcharge ceiling
    stated.
  - **Also on the page:** the NT$500 支付命令 (§77-19), what an objection does
    to it (§519), and the free mediation (鄉鎮市調解條例§23).
  - **When it asks instead of pricing:** several figures, a hedged figure, or no
    figure at all.
  - **Over the 168 stored sessions:** 28 complainant ladders are priced
    (小額 16, 簡易 8, 通常 4). 13 name the user's figures back and ask which one
    is the claim. 28 ask for the amount.

### Changed

- **Procedure articles are candidates only for procedure questions**
  (`retriever._drop_procedure_unless_asked`). Importing 民事訴訟法 alone took
  BM25-only recall from 321 to 319: §77-9 「因租賃權涉訟」 displaced 民法§450.
  With the gate, it reads 321 again.
  - `real_recall` goes from 348/356 to **349/356**, with `dense_fallbacks` 0
    and 5.9 unexpected articles per session, as before.
  - `mutation` reads 24 kinds at 100%, with **0/3,758** false positives.
  - `blindspots`, `realworld`, `judgment_qa` (with its held-out set) and
    `qualifier_audit` are unchanged.
- **`honesty_probe` reads 16/20 · 2/15** (it was 18/20). The two questions it
  no longer refuses, oos-14 (支付命令) and oos-15 (小額訴訟), were written as
  「民事訴訟法 absent」 and are now answered from it. Their expected values were
  not edited.
- **The README and the page open with what the tool does for the person**, in
  Chinese, and point at the Space. Install is one command per line, and the
  「答錯了」 issue form is bilingual. The page's top line no longer lists
  engineering figures.

### Fixed

- **分析研判 on the page showed the model's markdown** as literal 「**」 and a
  lone 「###」 line (`app._plain`).
- **The 存證信函 quoted only each article's first paragraph**, so a tenant's
  letter cited §432's duty of care without the 但書 that exempts ordinary wear.
  It now quotes each article whole.
- **「再問一件事就好」 was followed by three questions.** The intake now counts
  the fields still open and says 「最多再問兩件／三件事」 when more than one is
  left (`flow._questions_ahead`).
- **Ollama running without the model** answered every call with 404, which the
  page showed as a bare 「錯誤」. The page and the CLI now say which model to
  `ollama pull` (`ollama_available(model=)`).
- **「押金兩個月共三萬二」 was read as a monthly rate** and dropped from the
  litigation rung; after 共／合計／總計／加起來 it is the claim.

## 0.2.0 — 2026-10-21

The first version with a changelog, covering everything since `23906c0`
(2026-08-17). It is the release in which the public demo answers the question
people bring most — does my position hold up (16 of 33 questions sampled from
PTT) — instead of saying it has no model: 分析研判 is written by Qwen2.5-7B on
ZeroGPU, and every citation it makes is still checked by code afterwards. Around
that, the stance question is read the way it is offered (32 of 33 replies, from
10); the court judgments shown beside an answer are ones the question should cite
(87%, from 28.6%; 84% on twelve questions held out); 49 more judgments come from
the public 裁判書查詢 site; the checker grades itself on 24 kinds of planted error
instead of 17; and CI gates that could never fail now can.

### Added

- **分析研判 on the public Space** (RESULTS §12). `dialogue/hf_llm.py` runs
  `Qwen/Qwen2.5-7B-Instruct` through transformers inside `@spaces.GPU`, and
  retrieval's dense half embeds with `BAAI/bge-m3` through sentence-transformers
  (the `space` extra). Both switch on from `SPACES_ZERO_GPU` alone; locally
  Ollama stays the default and nothing changes.
  - Measured locally on golden_v2 at temperature 0, same pipeline: **7 of 241
    citations flagged (2.9%)**, against llama3.1's 27 of 325 (8.3%). Each
    model's run reproduced byte for byte.
  - The sentence-transformers embedding reads the same as Ollama's:
    `real_recall` 348/356, `honesty_probe` 18/20 · 2/15.
  - On the Space: 593 tokens in 15.6 s, all three citations traceable.
    `GPU_SECONDS` is 60, which allows an unauthenticated visitor two answers a
    day.
- **The bare model, measured** (RESULTS §12.1). `ablation --conditions bare
  --official` checks every citation of a model asked with no pipeline against the
  11,803 laws and regulations of the 全國法規資料庫 open data. qwen2.5:7b, one
  sample at temperature 0: **30 of 231 citations name a law that does not
  exist** (「噪音防制法」 13 times; the law is 噪音管制法). Gated, a nonexistent law
  never reaches the page unflagged. Runs save per question and resume;
  `--from-json` re-buckets a saved run without calling the model.
- **49 judgments from the public 裁判書查詢 site** (`legal_agent/data/fjud.py`,
  RESULTS §10–§11): no account, at least 3 s between requests with no setting to
  lower it, cached under `LEGAL_AGENT_HOME` so a rerun resumes. Shipped judgments
  386 → **435**; dispute families with at least three same-kind judgments
  15/25 → **23/25**.
- **A judgment citation acceptance set** (RESULTS §11):
  `evals/judgment_qa_v1.json`, 38 questions, and
  `evals/judgment_qa_holdout_v1.json`, 12 questions written before any fix and
  never tuned against. The judgments each question should cite are derived by
  rule and frozen in the file; a test re-derives them.
- **Seven seeded-error kinds** (RESULTS §4): 17 → **24**, each at 100% with
  0/2,921 false positives. Among them `docnum_adjacent_amount`, 0/2,921 caught
  before its fix, and `real_positional_amount`, 344/344 false positives before
  its fix.
- **Eight vocabulary rows** for articles plain words never reached: the
  definitions of 使用借貸, 保證, 贈與, 抵押權 and money left in 寄託, plus 委任
  reporting, 承攬 payment and 社維§72①.

### Changed

- **Which judgments are shown** (RESULTS §11). Among equal article overlap, a
  judgment whose 案由 is the same kind as an article it shares goes first. With
  the backfill and the vocabulary rows, on the 38 questions: judgments shown that
  the question should cite **18/63 → 87/100**, questions given at least one
  11 → 35, pages pointing the reader at another kind of dispute 17 → **0**. Held
  out: 1/23 → **27/32**, 1 → 11 of 12, and 8 → 0.
- **The stance answer is read as offered** (RESULTS §8.2). 「對方在向你要求」, the
  question's own second option, used to put the visitor in the opposite seat.
  Money demanded *of* the reader (向我要, 跟我要, 要我…還/付/賠/退) is now checked
  first, and the reply right after the question can answer by position (前者 /
  後者). On a 33-reply probe **10/33 → 32/33, reversed 4 → 0**; on the 168 stored
  sessions, seat unknown 85 → 71, all 21 changed seats read one by one.
- **The 存證信函 quotes its three 依據 and no period.** It used to append the first
  period found anywhere in the window, which for 退租押金 told the landlord about
  合夥人退夥 (民法§686). A period reached the letter in 68 of 168 sessions and was
  an expected article in 11.
- **The deadline step quotes periods of the case's own dispute** (RESULTS §8.2).
  退租押金's recommended first step was 「先確認期限」 citing the same 民法§686. A
  period is now quoted from the first three articles (the answer's citations
  first), from one of the same kind, or from a 時效 rule. On the 168 stored
  sessions, hybrid retrieval as on the Space: **93 → 72 references, expected
  articles 16 → 16**; BM25 only, 102 → 82 and 16 → 14.
- **The answer is what follows the last `</think>`**, so a model that reasons in
  the open no longer puts the prompt's own rules on the page.
- **The heading gates read markdown headings** (RESULTS §12). The gate that moves
  model prose out from under 法律明文 matched `**法律明文**` only and never ran on
  `### 法律明文`; an empty 實務見解 heading is written back as 「(無)」, only when no
  函釋 or 行政實務見解 was retrieved. Qwen answers with all three headings
  20/27 → **26/27**.
- **The README is one page**: the method, and three numbers with what each does
  not say. `evals/RESULTS.md` went from 2,218 to about 830 lines with one table
  of current numbers; the dated log moved verbatim to `evals/HISTORY.md`.

### Fixed

- **CI gates that could not fail.** Tests ran before the corpus was built, so the
  6 comparing published numbers with the corpus always skipped (0 skipped now,
  also from an empty `LEGAL_AGENT_HOME`). The retrieval-first mutation step piped
  into `tee` without `pipefail`. `qualifier_audit` run outside the repo root read
  2,923 sources instead of 6,407 and still exited 0. Four mutation kinds could
  generate zero cases while the run read 100%.
- **The citation checker.** A 文號 written right after a 條 citation swallowed it
  and switched the amount check off; positional digits (一〇〇〇〇) read as 0; a
  bare 萬 (數萬元) read as 0; on the 24 articles with more than one 款 list the 款
  axis stood down entirely (0/24 → 24/24).
- **Loading and retrieval.** One harvested judgment in the table stopped all 386
  shipped ones from loading; `python -m legal_agent.retrieval.dense` crashed on a
  fresh home; `retrieve(k=0)` returned the whole window.
- **The consultation.** Every respondent was told 「有人反映你這邊太吵」, a landlord
  in a deposit dispute included; 20 of 29 checklist fields printed raw keys;
  manual mode printed 「請呼叫 advance_to_stage3()」.
- **The Space's first deploy** failed every model call with
  `No CUDA GPUs are available`: one sentence-transformers forward pass in the
  main process left every forked GPU worker without a card. The embedding now
  runs in its own process (`retrieval/st_worker.py`), its vectors bit-identical.
- **Redaction** missed 被移送人 in 社維法 rulings and 訴外人 named in a 主文. Both
  are covered; the 386 judgments already shipped are byte-identical.

### Removed

- About 2,600 lines of code nothing called, each checked by grep: the hand-entry
  `cli.py`, `evaluation/hallucination_check.py`, `prompts/`, `models.Judgment`
  and `models.SourceHierarchy`, and the mutation "B6 sweep", which printed
  「規則存活:是,可提交」 on every run and fired on 0 of the 4 cases it was written
  for.
