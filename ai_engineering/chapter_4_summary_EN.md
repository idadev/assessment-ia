# Chapter 4 — Evaluate AI Systems (Summary)

> A model only has value if it serves its intended purpose, so it must be evaluated **in the context of its application**, not in the abstract.

The chapter has three parts: (1) **evaluation criteria**, (2) **model selection** (benchmarks, leaderboards, API vs. self-hosting), and (3) **designing an evaluation pipeline**.

---

## 1. Evaluation Criteria

### Evaluation-driven development
- A deployed application that can't be evaluated is worse than one never deployed: it costs money to maintain and nobody knows whether it helps.
- By analogy with TDD, **define evaluation criteria before building**.
- The most common enterprise applications are those whose success is easy to measure: recommender systems (engagement), fraud detection (money saved), code generation (functional correctness), and close-ended tasks like classification.
- The catch: only pursuing measurable use cases is like looking for your keys under the lamppost. The author considers **evaluation the biggest bottleneck to AI adoption**.

Four buckets of criteria (example: summarizing a legal contract):

| Bucket | Question |
|---|---|
| Domain-specific capability | Does the model understand legal contracts? |
| Generation capability | Is the summary coherent and faithful? |
| Instruction-following | Does it respect the requested format and length? |
| Cost & latency | How much does it cost and how long does it take? |

### 1.1 Domain-specific capability
- Constrained by architecture, size and especially **training data**: a model that never saw Latin won't understand Latin.
- Evaluated with public or private domain benchmarks, usually through **exact evaluation**.
- **Code**: functional correctness is the standard, but **efficiency** also matters (BIRD-SQL compares the generated query's runtime to the ground truth's). **Readability** has no exact metric, so it falls back on subjective evaluation (AI judges).
- **Non-code**: mostly **multiple-choice questions** (about 75% of lm-evaluation-harness tasks in April 2024: MMLU, AGIEval, ARC-C…).
  - Pros: easy to create, verify and compare against a random baseline (25% with four options).
  - Cons: highly sensitive to prompt formatting (an extra space or a "Choices:" label can flip answers). They test **discriminating** good answers, not **generating** them. They suit knowledge and reasoning, not summarization, translation or essay writing.
  - Classification is a special case of MCQ where every question has the same choices (metrics: precision, recall, F1).

### 1.2 Generation capability
- Legacy from NLG: **fluency** and **coherence** mattered a lot in the 2010s. They matter less today except for weak models, creative writing or low-resource languages, and can be evaluated by an AI judge or perplexity.
- The main new issues are **hallucinations** (factual consistency) and **safety**.

#### Factual consistency
- **Local**: checked against a provided context (summaries, support chatbots vs. company policy, business analysis).
- **Global**: checked against open knowledge (general chatbots, fact-checking).
- The hardest part is often **deciding what the facts are**: which sources to trust, misinformation, the absence-of-evidence fallacy. Models rely heavily on page relevance and largely ignore credibility cues such as references or neutral tone.
- **Tip**: find the query types where your model hallucinates most and weight your benchmark toward them. Typical cases are niche knowledge (VMO vs. IMO) and questions about things that don't exist.
- **Techniques**:
  - **AI as a judge**: GPT-3.5/4 beat earlier methods. GPT-judge (TruthfulQA) reaches 90–96% agreement with humans.
  - **Self-verification (SelfCheckGPT)**: generate N responses. If they disagree, the original is likely hallucinated. Effective but expensive.
  - **Knowledge-augmented verification (SAFE, DeepMind)**: (1) split the response into statements, (2) make each self-contained, (3) generate search queries, (4) check each statement against the results.
  - **Textual entailment (NLI)**: classify premise/hypothesis pairs as entailment, contradiction or neutral. Small specialized classifiers work well (e.g., DeBERTa-v3-base-mnli-fever-anli, 184M parameters).
- **Benchmark**: TruthfulQA (817 questions, 38 categories, human expert baseline 94%). Factual consistency is a key criterion for **RAG**.

#### Safety
- Harm categories: inappropriate language, harmful recommendations or tutorials, hate speech, violence, stereotypes, political or religious bias (GPT-4 rated left/libertarian, Llama more authoritarian per Feng et al., 2023).
- Detection: general AI judges, providers' moderation tools, or **specialized toxicity classifiers**, which are smaller, faster and cheaper (Perspective API, Skolkovo's classifier…).
- Benchmarks: RealToxicityPrompts (100,000 prompts), BOLD.

### 1.3 Instruction-following capability
- If the model can't follow instructions, good prompts won't save it. Essential for **structured outputs** (JSON, regex), but broader than that: vocabulary constraints (e.g., Ello's children's stories), style, and so on.
- Difficulty: easily **conflated** with domain capability (can't the model write a *lục bát* poem, or didn't it understand the request?). Poor results can also stem from poor instructions.
- **IFEval (Google)**: 25 **automatically verifiable** instruction types (keywords, length, bullet count, JSON…). The score is the fraction of instructions followed.
- **INFOBench**: broader scope (content, linguistic and style constraints). Each instruction is broken into **yes/no criteria**, and the score is the fraction of criteria met. GPT-4 proved a reliable, cost-effective judge: less accurate than experts, better than Mechanical Turk workers.
- **Tip**: build **your own benchmark** with your own instructions (YAML output, no "As a language model"…).
- **Roleplaying**: 8th most common use case per LMSYS, and key for game NPCs, AI companions and writing assistants. Evaluate both **style** and **knowledge**, including what the character should *not* know (spoilers). Benchmarks: RoleLLM, CharacterEval. Evaluation mostly relies on AI judges and heuristics.

### 1.4 Cost and latency
- Balance quality, latency and cost (**Pareto optimization**): decide what's non-negotiable, filter on it, then pick the best of what remains.
- Latency metrics: time to first token, time per token, time between tokens, time per query… Latency also depends on the prompt and sampling settings.
- Separate **must-have** from **nice-to-have**: high latency is usually an annoyance, not a deal breaker.
- **APIs**: priced per token, with a cost per token that stays roughly flat at scale. **Self-hosting**: the cost is compute, and cost per token drops with volume. Revisit the choice as scale changes.
- Table 4-3 gives a sample grid: criterion, metric, benchmark, hard requirement, ideal target.

---

## 2. Model Selection

What matters is not the best model overall but **the best model for your application**. Selection is repeated at each adaptation stage (prompting, finetuning…).

### Workflow
- **Hard attributes**: impossible or impractical to change (license, training data, size, privacy policy).
- **Soft attributes**: improvable (accuracy, toxicity, factual consistency). The same property can be either depending on context: latency is soft if you host the model, hard if you use someone else's API.
- **Four iterative steps**:
  1. Filter out models whose hard attributes don't fit.
  2. Shortlist using public information (benchmarks, leaderboards).
  3. Experiment with your own evaluation pipeline.
  4. Monitor in production and collect feedback.

### Build vs. Buy: model API or open source?
- **Terminology**: *open weight* (weights public, data not) vs. *open model* (data public too). Most "open source" models are open weight only.
- **Licenses**: many are custom (Llama Community License…), some are Apache 2.0 (Gemma, Mistral-7B). Questions to ask: is commercial use allowed? With what restrictions (Llama's 700M monthly active user threshold)? Can outputs be used to train other models (distillation)?
- APIs are offered by model developers, cloud providers or third parties, and the same model may perform slightly differently across providers.

**Seven decision axes:**

| Axis | Model API | Self-hosting |
|---|---|---|
| Data privacy | Data leaves the organization, with risk of leaks (Samsung) or reuse (Zoom's terms change) | Data stays in-house |
| Data lineage / copyright | Contracts can offer protection | Fewer legal safeguards |
| Performance | The best model will likely be closed | The gap is closing, but open source will probably stay a bit behind (incentives and lack of user feedback) |
| Functionality | Scaling, function calling, structured outputs out of the box, but logprobs often missing | Access to logprobs and intermediate outputs, but you build everything |
| Cost | API fees, which can explode at scale | Talent, time, engineering |
| Finetuning | Only if the provider allows it | Possible (finetuning, quantization), if the license allows |
| Control / transparency | Rate limits, risk of losing access, unannounced version changes, over-censoring (Convai case) | Can freeze a model and inspect changes |
| On-device | Impossible without internet | Possible but hard |

Good practices: prefer a model behind a **standard API** (often OpenAI-compatible) so you can swap models easily, and one with **strong community support**.

### Navigating public benchmarks
- There are thousands (BIG-bench alone has 214). Evaluation harnesses bundle them: lm-evaluation-harness (400+), OpenAI evals (~500).
- **Public leaderboards**: useful but limited by compute, so they include few benchmarks (Open LLM Leaderboard went from 4 to 6). Selection criteria are often unclear (HELM and Hugging Face shared only 2 benchmarks). Benchmarks saturate fast: in June 2024 Hugging Face switched to MMLU-PRO, MATH lvl 5, GPQA, MuSR, BBH and IFEval.
- **Benchmark correlation**: highly correlated benchmarks are redundant and amplify bias. WinoGrande, MMLU and ARC-C are strongly correlated, TruthfulQA much less.
- **Aggregation**: plain averaging (Hugging Face) treats all scores as equivalent. HELM uses **mean win rate** instead.
- **Custom leaderboard**: pick recent benchmarks relevant to your use case, check their reliability, weight them by your priorities. You may need to run evaluations yourself, which is expensive (full HELM on 30 models cost $80K–100K).
- The goal is only to **shortlist** a few models for more rigorous testing.

### Data contamination
- The model was trained on the test data and memorizes answers (see the satirical paper "Pretraining on the Test Set Is All You Need").
- Usually **unintentional** (web scraping, shared sources), sometimes **intentional for good reasons** (training the final model on high-quality benchmark data).
- **Detection**:
  - **N-gram overlap** (e.g., 13 matching tokens): accurate but costly, and requires access to training data.
  - Unusually low **perplexity**: less accurate but much cheaper.
- Good practices: report the contamination rate and scores on the clean subset, and keep part of the test data private. GPT-3 had 13 benchmarks with at least 40% of their data in training.
- **Public benchmarks help weed out bad models, not find the best one.**

---

## 3. Designing Your Evaluation Pipeline

### Step 1 — Evaluate all components
- Evaluate the end-to-end output **and** each intermediate output (e.g., extracting the current employer from a résumé: PDF → text, then text → employer).
- **Turn-based** (quality of each output) vs. **task-based** (was the task completed, and in how many turns?). Task-based matters more to users, but task boundaries are fuzzy. Example: BIG-bench's *twenty_questions*.

### Step 2 — Create an evaluation guideline
- **The most important step**: an ambiguous guideline yields misleading scores.
- Define what the application should do **and what it shouldn't** (out-of-scope inputs).
- **Define criteria**: a correct answer isn't always a good one (LinkedIn: "You are a terrible fit" is accurate but unhelpful). On average, users apply 2.3 criteria per application (LangChain). Example: relevance, factual consistency, safety.
- **Scoring rubrics with examples**: pick a scale (binary, 1–5, -1/0/1…), illustrate each score, and validate with humans.
- **Tie to business metrics**: e.g., 80% factual consistency lets you automate 30% of support requests, 98% lets you automate 90%. Set a **usefulness threshold**. Beware engagement metrics that can push toward addictive features.

### Step 3 — Define methods and data
- **Methods**: match each criterion (toxicity classifier, semantic similarity, AI judge). Mix them, e.g., a cheap classifier on 100% of traffic plus an expensive AI judge on 1%. Use **logprobs** when available (confidence, perplexity). Humans remain the North Star, even in production (LinkedIn reviews up to 500 conversations a day). Plan for **user feedback** in production.
- **Annotated data**: prefer production data. **Slice** it to catch bias, debug, find improvements and avoid **Simpson's paradox**. Keep several sets: real distribution, frequent failures, typos, out-of-scope… In short: *if you care about something, put a test set on it.*
- **Size**: check stability with **bootstrapping**. OpenAI's rule of thumb: every 3× smaller difference to detect needs 10× more samples (30% → ~10, 10% → ~100, 3% → ~1,000, 1% → ~10,000 for 95% confidence). Recommended minimum: 300 examples, ideally 1,000.

### Evaluate your evaluation pipeline
- Does it give the right signals (do better responses score higher, and does that translate to business outcomes)?
- Is it reliable and reproducible (variance, judge temperature at 0)?
- How correlated are the metrics?
- How much cost and latency does it add?

### Iterate
- Criteria evolve with needs, but the pipeline must stay consistent enough to guide development.
- **Track every variable**: data, rubric, AI judge prompt and sampling settings.

---

## Key takeaways
- Define criteria **before** building, and tie them to business metrics.
- Four buckets: domain capability, generation (factual consistency, safety), instruction-following, cost and latency.
- API vs. self-hosting depends on seven axes and should be revisited regularly.
- Public benchmarks are **often contaminated** and loosely aggregated: use them to filter, not to decide.
- No evaluation method is perfect. **Combining approaches** reduces their individual biases.
