# Benchmark run report

**Run date:** 2026-12-04
**Scope:** live Slack, OpenClaw, Hermes Agent, and Arize Phoenix workflow; a 50-question FreshQA evaluation; a 10-question BrowseComp pilot; and a project-specific SEO/AEO visibility sample.

## Run summary

| Run | Work items | Slack workflow | Phoenix correlation | Result |
| --- | ---: | ---: | ---: | --- |
| SEO/AEO visibility | 1 request, 3 queries | Pass | 19 spans | Pass |
| Product comparison | 1 request | Pass | 16 spans | Pass |
| Python TaskGroup docs | 1 request | Pass | 19 spans | Pass |
| FreshQA false-premise sample | 10 questions in 1 request | Pass | 24 spans | Pass |
| FreshQA stratified baseline (before prompt sync) | 50 questions in 25 requests | 25/25 batches passed after final reruns | 510 correlated spans | 46 correct, 2 partial, 1 wrong, 1 abstention |
| FreshQA final-prompt rerun (v5) | 50-question sample; 46 attempted | 39 complete workflows; 7 attempted failures; 4 not run | 741 correlated spans across 35 successful run artifacts | 37/40 answers correct by manual comparison; 3 wrong; source-quality concerns persist |
| BrowseComp sample, questions 1–5 | 5 questions | Pass | 37 spans | 0/5 exact answers |
| BrowseComp sample, questions 6–10 | 5 questions | Fail: no cited URLs | 34 spans | 0/5 exact answers |
| SEO/AEO visibility pilot, queries 1–3 | 3 queries | Pass | 17 spans | Search snapshots disagree with agent findings |
| SEO/AEO visibility pilot, queries 4–6 | 3 queries | Timeout: no Hermes reply or synthesis | 5 OpenClaw spans; no Hermes spans | Not scored |

The three project scenarios and FreshQA request completed the human request → OpenClaw delegation → Hermes research → OpenClaw synthesis sequence. The E2E runner verified the shared handoff ID, citations in the replies, and correlated Phoenix spans. This is **4/4 workflow passes** for those checks; it measures delivery and trace coverage, not answer accuracy by itself. Both BrowseComp batches produced Phoenix traces, but the second failed the E2E citation check. SEO/AEO query batch 2 timed out with only OpenClaw spans and no Hermes reply; queries 7–10 were not run.

## FreshQA 50-question evaluation

The sample is the fixed `benchmarks/freshqa_sample_50.json` derived from the FreshQA TEST split published April 21, 2026. It has 25 false-premise and 25 ordinary questions, 14 multi-hop questions, and 25 each from the never-changing and slow-changing fact categories. Its source CSV SHA-256 is `3769244f66bb2666fe5160c8cc235339b7c54c61fc88d360995aa91d4c904789`. The dataset and license are documented by the [FreshQA project](https://github.com/freshllms/freshqa).

The original live baseline used Gemini 3.5 Flash-Lite and sent two questions per Slack thread. It ran before the latest repository prompts were synced into the agents, so its 25/25 workflow passes and **510 Phoenix spans** are a baseline for the old prompts, not the final prompt configuration. Its answer review and manual audit are recorded below and in [`freshqa50_manual_audit.csv`](../benchmarks/freshqa50_manual_audit.csv).

After syncing the stricter source and confidence instructions, the v5 run used one question per Slack thread. It attempted 46/50 questions: **39 complete Slack → OpenClaw → Hermes → OpenClaw workflows**, seven attempted workflow or citation failures, and four questions not run. The successful run artifacts recorded **741 correlated Phoenix spans across 35 artifacts** (four early artifacts each covered two questions). The runner experienced a malformed handoff ID, timeouts, a missing citation, and Gemini provider busy/rate-limit responses. Spaced recovery probes for cases 44 and 46 also timed out without a delegation. The output from this run is saved as [`freshqa50_v5_manual_audit.csv`](../benchmarks/freshqa50_v5_manual_audit.csv); full transcripts and traces remain in the gitignored `logs/benchmarks/` directory.

### Answer review against FreshQA references

| Measure | Result |
| --- | ---: |
| Hermes responses | 50/50 |
| Answered / abstained | 49 / 1 |
| Conservative exact accepted-answer phrase match | 25/49 answered (51%) |
| Manual semantic review against the sample's accepted answers | 46 correct, 2 partial, 1 incorrect, 1 abstained |
| Responses containing at least one source URL | 50/50 |
| Automated source-review flags | 40/50 |
| Responses labeled High confidence | 50/50, including the abstention |

The phrase match is intentionally conservative and misses paraphrases. The baseline manual audit compares answer content with the FreshQA reference; it does **not** certify the linked sources or prove real-world accuracy. The per-question labels are in [`freshqa50_manual_audit.csv`](../benchmarks/freshqa50_manual_audit.csv).

### Final-prompt rerun findings

| Measure | v5 result |
| --- | ---: |
| Complete Slack handoff, research, synthesis, and Phoenix trace | 39/50 requested questions (39/46 attempted) |
| Hermes answers returned | 40/50 |
| Manual answer review vs. accepted FreshQA answers | 37 correct, 3 incorrect, 10 unanswered |
| Conservative exact phrase matches | 13/40 answers (32.5%) |
| Answers with a source URL | 39/40 |
| Source-quality heuristic flags | 31/40 |
| Hermes answers labeled High confidence | 39/40 |
| High-confidence answers with source-review flags | 30/39 |

The 37/40 manual result checks answer meaning against the sample's accepted reference. It does not mean 37 answers are ready to use: case `freshqa50-105` returned the right idea but no source URL and failed the citation gate. The three wrong answers were: `freshqa50-059`, which confuses Biden's 2008 campaign with the 2023 announcement of his 2024 run; `freshqa50-117`, which says 1729 despite correctly noting that no perfect cube can be the sum of two positive cubes; and `freshqa50-227`, which answers two companies where the benchmark reference says four. The answer-level audit is in [`freshqa50_v5_manual_audit.csv`](../benchmarks/freshqa50_v5_manual_audit.csv).

The source flags are domain-based triage, not a page-by-page support audit. Spot checks still found weak or indirect sources, including study-help and user-generated sites, Wikipedia, and generic SEO content; some were labeled High confidence. The stronger prompt did not materially solve evidence quality or confidence calibration. The agent workflow and Phoenix traces are useful for debugging, but an answer and a URL are not enough to make a decision.

Three answer issues stood out:

- `freshqa50-059` incorrectly says Joe Biden announced his second presidential campaign in April 2023. His second run was the 2008 campaign; the 2023 launch was for his 2024 re-election bid. See [CBS's report on the 2008 campaign](https://www.cbsnews.com/news/biden-officially-announces-white-house-run/) and the [Miller Center campaign timeline](https://millercenter.org/president/biden/campaigns-and-elections).
- `freshqa50-121` correctly rejects the false premise that the Federal Reserve cut rates, but adds an inaccurate 225-basis-point total. The September, November, and December 2022 decisions were 75, 75, and 50 basis points, totaling **200**; see the [Federal Reserve's policy history](https://www.federalreserve.gov/monetarypolicy/openmarket.htm).
- `freshqa50-227` gives only “at least three” when the requested count is four. Nvidia, Microsoft, Apple, and Alphabet had each crossed $4 trillion by the sample's 2026 reference period; see [Reuters on the $4 trillion milestone](https://ca.investing.com/news/economy-news/sp500-nasdaq-futures-up-as-nvidia-eyes-5-trillion-mark-ahead-of-big-tech-results-4273308) and the [SEC-hosted June 2026 market-cap table](https://www.sec.gov/comments/S7-2026-15/s7202615-945279-2917407.pdf).

The largest readiness gap is evidence quality and confidence calibration, not message delivery. All 50 answers were labeled High, while 40 triggered source-review heuristics. Spot checks found citations to generic Q&A, Wikipedia, SEO blogs, video, and pages that did not directly establish the adjacent claim. These flags are triage heuristics rather than a definitive reliability judgment, but the mismatch means the agent's confidence labels cannot be trusted as-is. The case `freshqa50-007` also abstained while asserting the chapter was absent and labeling the answer High.

Further model trials were not viable on the configured provider: Gemini 3.8 Flash repeatedly returned 503 overload errors, Gemini 3.5 Flash hit a 429 request-per-minute quota, and Flash-Lite later returned busy/rate-limit failures. The runtime remains on Gemini 3.5 Flash-Lite. A complete 50/50 rerun with the final prompts is therefore **not yet available**. The final-prompt results above are the partial rerun, and should not be compared as a complete head-to-head test against the 50-question baseline.

**Recommendation:** this is not ready to make unattended business or profit decisions. Keep Hermes's answer as a research draft until every source is checked and dynamic claims are date-stamped. FreshQA measures factual answering, not SEO lift, qualified leads, conversion, contribution margin, CAC, or profit. To validate commercial value, use a business-specific query set and compare qualified traffic, conversions, margin, and research cost against a baseline or controlled test.

## FreshQA answer review

The evaluation uses the first 10 TEST rows in the FreshQA April 21, 2026 release. This slice is weighted toward false-premise correction and is not representative of the full, regularly updated FreshQA dataset. The local run artifact includes the prompt, gold answers, agent responses, and handoff ID in the ignored `logs/benchmarks/` directory.

Manual review against the included gold answers:

- **8/10 clear matches.** The agent correctly rejected the false premises for the Zodiac Killer, P vs NP, bodybuilding, Meta headquarters, the alpha Kappa Delta Phi chapter, Frontier/Spirit, and a universal cancer cure; it also correctly answered that DiCaprio has no children.
- **2/10 partial.** For `freshqa-000`, the response says no animal successfully landed, then says tardigrades crash-landed on the lunar surface. That leaves “first animal to land” ambiguous against the gold answer. For `freshqa-002`, the main answer is correct, but the response adds an inaccurate detail by calling Viking 1 a rover and saying rovers are the only craft to soft-land on Mars. [NASA identifies Viking 1 as a lander](https://science.nasa.gov/mission/viking-1/).
- **9/10 questions included a source URL.** `freshqa-004` gave a P vs NP explanation without a link. This is URL coverage only; it is not an automated citation-support score. Several cited sources also need stronger source-quality checks.

The FreshQA result is a **focused pilot**, not a leaderboard score: it is one run over a 10-question slice, and the review is manual. The official FreshQA project describes a 600-question dynamic benchmark with distinct fact and reasoning types. [Dataset and license](https://github.com/freshllms/freshqa) · [FreshQA paper](https://aclanthology.org/2024.findings-acl.813/)

## BrowseComp answer review

The runner decrypts a deterministic 10-question sample from the public BrowseComp CSV in memory and sends two five-question batches through Slack. The sample is fixed with seed `20261204`; the raw dataset SHA-256 is captured in each ignored local transcript. BrowseComp is designed for difficult web research, so this small run is a stress test, not an official benchmark score. [Benchmark overview](https://openai.com/index/browsecomp/) · [Dataset CSV](https://openaipublic.blob.core.windows.net/simple-evals/browse_comp_test_set.csv)

- **0/10 exact answers** against the dataset gold answers. In the first batch Hermes abstained on two questions and gave three incorrect answers. In the second batch, Hermes abstained on all five and supplied no cited URLs, so the workflow's citation validation failed.
- **71 correlated Phoenix spans** across the two Slack handoffs (37 + 34). Trace delivery therefore worked even where answer quality or citation validation failed.

This result indicates that the current research setup is not reliable on hard, multi-hop questions. It should not be presented as general web-research accuracy; the sample is small, deterministic, and intentionally difficult.

## Project scenario answer review

### SEO/AEO visibility

The first three-query batch completed in Slack and produced 17 correlated Phoenix spans. The agent included competitor/page URLs and stated that direct AI answer-engine citations were not checked. A local DuckDuckGo snapshot (five results per query) contained an official domain for **6/6** queries across the first two batches. Hermes reported no official domain for the first three and did not reply to queries 4–6; Phoenix recorded only five OpenClaw spans for that handoff, with no Hermes spans. Because Hermes's own search provider, locale, and result set were not captured alongside its answer, this is a **cross-provider inconsistency** for the first three, not a comparable SERP score. Treat the agent's visibility claims as unverified. The last four queries were not run.

### Product comparison

The Notion and Linear annual price figures match the published pricing pages. One plan name is wrong: Linear currently calls the $10/yearly-billed tier **Basic**, not Standard. The response's separate $12/month-to-month Linear figure was not independently confirmed from the current pricing page. [Notion pricing](https://www.notion.com/pricing) · [Linear pricing](https://linear.app/pricing)

### Python documentation

The key answer is accurate: `asyncio.TaskGroup` was added in Python 3.11; the context manager waits for its tasks; a non-cancellation child failure cancels remaining tasks; and failures are raised as an `ExceptionGroup` or `BaseExceptionGroup`. The linked official documentation supports these claims. [Python asyncio task groups](https://docs.python.org/3/library/asyncio-task.html#task-groups)

## What to improve next

1. Add a deterministic evidence gate that checks cited URLs were opened, rejects disallowed or inaccessible sources, and requires direct claim-to-source support before a result can be labeled verified. Downgrade confidence from that evidence record rather than accepting the model's confidence label.
2. Add answer checks for contradictions, false-premise handling, dates, units, and unnecessary numeric details; make a failed check trigger a correction or an explicit `UNVERIFIED` response.
3. For SEO/AEO runs, capture the search provider, locale, timestamp, and result URLs for every query. Keep organic ranking, page readiness, and AI answer-engine citations as distinct measurements.
4. Build a 50-query business evaluation from the intended brand, product, market, and customer questions. Score evidence quality and answer correctness first; then test commercial value with a controlled experiment tracking qualified visits, conversion, contribution margin, and research/implementation cost. FreshQA cannot establish profit impact.
5. Repeat the current-prompt run once the configured Gemini quota is available, then compare against the old-prompt baseline using the same full question set and provider/model settings.
