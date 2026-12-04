# Benchmark run report

**Run date:** 2026-12-04
**Scope:** live Slack, OpenClaw, Hermes Agent, and Arize Phoenix workflow; a 10-question FreshQA sample; a 10-question BrowseComp pilot; and a project-specific SEO/AEO visibility sample.

## Run summary

| Run | Work items | Slack workflow | Phoenix correlation | Result |
| --- | ---: | ---: | ---: | --- |
| SEO/AEO visibility | 1 request, 3 queries | Pass | 19 spans | Pass |
| Product comparison | 1 request | Pass | 16 spans | Pass |
| Python TaskGroup docs | 1 request | Pass | 19 spans | Pass |
| FreshQA false-premise sample | 10 questions in 1 request | Pass | 24 spans | Pass |
| BrowseComp sample, questions 1–5 | 5 questions | Pass | 37 spans | 0/5 exact answers |
| BrowseComp sample, questions 6–10 | 5 questions | Fail: no cited URLs | 34 spans | 0/5 exact answers |
| SEO/AEO visibility pilot, queries 1–3 | 3 queries | Pass | 17 spans | Search snapshots disagree with agent findings |
| SEO/AEO visibility pilot, queries 4–6 | 3 queries | Timeout: no Hermes reply or synthesis | 5 OpenClaw spans; no Hermes spans | Not scored |

The three project scenarios and FreshQA request completed the human request → OpenClaw delegation → Hermes research → OpenClaw synthesis sequence. The E2E runner verified the shared handoff ID, citations in the replies, and correlated Phoenix spans. This is **4/4 workflow passes** for those checks; it measures delivery and trace coverage, not answer accuracy by itself. Both BrowseComp batches produced Phoenix traces, but the second failed the E2E citation check. SEO/AEO query batch 2 timed out with only OpenClaw spans and no Hermes reply; queries 7–10 were not run.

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

1. Add a response rubric that catches contradictory or unnecessary factual details, not only whether the main answer is present.
2. Validate that each cited URL supports the adjacent claim, with a human review for high-impact or dynamic facts.
3. For SEO/AEO visibility runs, store the search provider, locale, timestamp, and source result URLs for each query. Keep AI answer-engine checks explicitly separate.
4. Expand beyond this 10-item FreshQA slice and repeat runs before comparing prompts or models.
