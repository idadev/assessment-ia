# Chapter 3 — Evaluation Methodology

## Central idea

The more AI systems are used, the greater the potential consequences of failure. Evaluation is therefore not an optional final check: it is how teams identify risks, measure actual system quality, and guide improvement. Evaluating foundation models is particularly difficult because their outputs are open-ended, diverse, and often hard to verify.

This chapter presents several approaches to automatic evaluation: language-modeling metrics, functional correctness, similarity to reference data, AI judges, and comparative model evaluation. No single method is sufficient for every task. Methods should be combined according to the use case, while human evaluation remains important.

## 1. Why foundation models are difficult to evaluate

Foundation models are harder to evaluate than traditional machine-learning models for several reasons:

- **Open-ended outputs:** many different answers may be correct for the same input, so it is difficult to create an exhaustive set of reference answers.
- **Hard-to-judge quality:** an answer can sound fluent and coherent while being wrong. Evaluation may require fact-checking, reasoning, or domain expertise.
- **Black-box models:** architecture, training data, and training processes are often unavailable. Developers may therefore have to evaluate models mainly by observing their outputs.
- **Rapidly saturated benchmarks:** once a model reaches a benchmark’s maximum score, the benchmark can no longer distinguish progress. GLUE was followed by SuperGLUE, NaturalInstructions by Super-NaturalInstructions, and MMLU by MMLU-Pro.
- **A broader evaluation scope:** general-purpose models must be evaluated not only on known tasks, but also to discover new capabilities and limitations.

The chapter argues that investment and tooling for evaluation lag behind investment in models, training, and orchestration. A few prompts and visual inspection (“vibe checks”) may be enough to get started, but they do not support reliable, continuous improvement.

Evaluation must be considered at the level of the whole system. Teams should first identify likely failure modes and then design evaluations that expose them. This may require redesigning the system to make failures observable.

## 2. Language-modeling metrics

These metrics measure a language model’s ability to predict the next token. They provide information about the underlying language model and can act as proxies for some downstream capabilities, although they do not fully explain downstream performance.

### Entropy

**Entropy** measures the average amount of information carried by a token. Higher entropy means the next token is less predictable and requires more bits to represent.

### Cross-entropy

**Cross-entropy** measures how difficult it is for a model to predict tokens in a dataset. It depends on:
- the intrinsic entropy of the data;
- the divergence between the true data distribution \(P\) and the distribution learned by the model \(Q\).

This divergence can be expressed using Kullback–Leibler (KL) divergence. If the model perfectly learns the data distribution, KL divergence is zero and cross-entropy equals the data entropy. Training aims to minimize cross-entropy.

### BPC and BPB

Bits-per-character (**BPC**) and bits-per-byte (**BPB**) express how many bits are needed to represent a character or a byte. They can help compare models with different tokenizers, unlike bits per token, which are not directly comparable. BPB also accounts for differences in character encoding.

Cross-entropy can therefore be interpreted as a measure of how efficiently a model represents or compresses text.

### Perplexity

**Perplexity (PPL)** is the exponential of cross-entropy. It represents the model’s uncertainty when predicting the next token: lower perplexity means the model predicts the evaluated data more easily.

Its value depends heavily on the dataset and evaluation setup:
- structured data, such as HTML, is generally more predictable and tends to have lower perplexity;
- a larger vocabulary tends to increase perplexity;
- a longer context tends to reduce perplexity because the model has more information.

**Uses of perplexity:**
- tracking and comparing a model’s predictive ability on the same dataset;
- detecting possible benchmark contamination: unusually low perplexity may indicate that the model has already seen the benchmark data during training;
- contributing to training-data deduplication;
- identifying unusual or hard-to-predict text.

**Important limitations:** perplexity is not always a good measure of post-trained model performance (SFT, RLHF), because a model may become better at following instructions while becoming worse at next-token prediction. Quantization can also change perplexity in unexpected ways. Comparisons are meaningful only when datasets and calculation conditions are comparable. Computing perplexity also requires access to token probabilities or log-probabilities, which some providers do not expose.

## 3. Exact evaluation

An evaluation is **exact** when its judgment is unambiguous. The chapter covers two approaches: functional correctness and similarity measurements against reference data.

### 3.1 Functional correctness

Functional correctness checks whether a system actually performs the intended function. It is the metric most directly connected to an application’s objective.

Examples include:
- checking whether generated code runs and returns the expected results;
- checking whether an agent actually completes a restaurant reservation;
- measuring a game bot’s score;
- measuring an objective quantity, such as energy saved by a scheduling system.

For code generation, automated tests provide a natural way to verify correctness. Benchmarks such as **HumanEval** and **MBPP** use test suites. With **pass@k**, the model generates \(k\) solutions for each problem; a problem is considered solved if at least one solution passes all tests. Increasing \(k\) generally increases the chance of success, which must be considered when comparing models.

This approach is especially suitable when the outcome can be verified through execution or an objective measurement. However, functional correctness is difficult to automate for many real-world tasks.

### 3.2 Similarity to reference answers

When functional correctness cannot be measured directly, generated outputs can be compared with one or more reference answers, also called *ground truths* or *canonical responses*.

References are often created by humans, which can be expensive and slow. AI can help generate them, potentially followed by human review.

The chapter describes four approaches:

1. **Human or AI judgment:** an evaluator decides whether two responses are equivalent or similarly good.
2. **Exact match:** the output must exactly match one of the references. This works for short, unambiguous answers but is too strict for open-ended tasks. A correct answer phrased differently may be rejected.
3. **Lexical similarity:** measures overlap in words or word sequences (*n-grams*), or edit distance. Examples include BLEU, ROUGE, METEOR++, TER, and CIDEr. This primarily measures surface resemblance, not whether the meaning is correct.
4. **Semantic similarity:** compares meaning through numerical vectors (*embeddings*), for example using cosine similarity. BERTScore and MoverScore are examples of related metrics.

**Limitations of reference-based methods:**
- incomplete references can penalize correct answers;
- references themselves may contain errors;
- high lexical similarity does not guarantee correctness;
- semantic similarity depends on the quality of the embedding model and may require significant computation.

### 3.3 Embeddings and semantic similarity

An **embedding** is a numerical vector intended to represent the meaning or characteristics of data. Semantically similar items should have nearby vectors, which can be measured using cosine similarity and related metrics.

Embeddings are useful beyond evaluation: search, ranking, clustering, recommendation, anomaly detection, deduplication, and RAG systems. Their quality can be assessed by how well they preserve semantic relationships or by their utility on practical tasks. **MTEB** is a benchmark that evaluates embedding models across multiple tasks.

The chapter also introduces multimodal embeddings. **CLIP**, for example, learns a shared space in which an image representation and its associated text representation are close to each other. This enables text-based image search. Other work aims to create shared spaces across multiple modalities, such as text, images, audio, and 3D data.

## 4. AI as a Judge (LLM as a Judge)

An **AI judge** is a model used to evaluate a response generated by another model. It can evaluate a response on its own, compare it with a reference, or compare two generated responses.

### Why use an AI judge?

- It is faster and generally cheaper than human annotation.
- It can work without reference data, including in production.
- It can evaluate many criteria: relevance, correctness, coherence, toxicity, faithfulness to context, or hallucinations.
- It can explain its judgment, which helps with auditing.

The chapter reports studies showing strong correlations between some AI judges and human evaluators. This does not mean that every judge is reliable or that scores from different judges are interchangeable.

### Designing the judge prompt

The prompt should clearly specify:
- **the task** the judge must perform;
- **the criteria** it must apply, defined unambiguously;
- **the scoring system**: classes (good/bad), a discrete scale (for example 1–5), or a continuous score.

The chapter notes that language models generally handle classification better than numerical values. Short discrete scales, often from 1 to 5, appear preferable to continuous scores. Providing examples for each score can improve results.

An AI judge is not just a model: it is a system consisting of the model, its prompt, and its sampling parameters. Changing any of these changes the judge.

### Limitations of AI judges

- **Inconsistency:** the same judge may produce different scores depending on the prompt or across repeated runs. Examples in the prompt can improve consistency, but do not guarantee accuracy and increase cost.
- **Non-standardized criteria:** different tools may implement the same criterion, such as *faithfulness*, with different instructions and scoring systems. Their scores are not directly comparable.
- **Judge drift:** if the judge model or prompt changes, a score change does not necessarily mean the evaluated application improved. The judge must be versioned and controlled.
- **Cost and latency:** evaluating every response with a powerful model adds API calls, cost, and potentially user-facing delay. *Spot-checking* (evaluating a sample) reduces cost but also reduces coverage.
- **Biases:** self-bias (favoring its own answers), position bias (favoring the first answer), and verbosity bias (favoring longer answers).
- **Privacy and intellectual property:** using a proprietary judge may require sending data to an external provider, raising questions about data handling and commercial safety.

The chapter advises against trusting an AI judge when its model and prompt are not visible. AI judges should be supplemented with exact evaluation and/or human evaluation.

### Which model should act as the judge?

The judge can be stronger than, weaker than, or equal in capability to the model being evaluated:
- a **stronger judge** may make better judgments, but can be more expensive and slower;
- a **weaker judge** may be cheaper and faster, but its ability to assess stronger models must be validated;
- **self-evaluation** can serve as a sanity check or encourage a model to revise its answer, but it is exposed to self-preference bias.

The chapter highlights specialized judges:
- **Reward model:** scores a (prompt, response) pair;
- **Reference-based judge:** evaluates a response against one or more references;
- **Preference model:** predicts which of two responses users would prefer.

Small, specialized judges trained for specific criteria may be more reliable for those tasks than general-purpose judges.

## 5. Ranking models through comparative evaluation

There are two ways to rank models:

- **Pointwise evaluation:** evaluate each model independently and rank it by its score.
- **Comparative evaluation:** have two models answer the same prompt and ask an evaluator to choose the better response, optionally allowing a tie.

For subjective qualities, comparing two responses is often easier than assigning each one an absolute score. This approach is used by systems such as **Chatbot Arena**.

However, **preference is not the same as correctness**. Preference voting is useful only when evaluators know enough about the subject. Users should not be asked to choose between factual answers when they cannot tell which one is true: this can create misleading signals and misalign a model. Comparative evaluation is also different from A/B testing: in an A/B test, a user sees one variant at a time; in comparative evaluation, the user sees multiple responses simultaneously.

### Computing rankings

Each head-to-head comparison is a *match*. A model’s win rate against another model is the proportion of matches it wins. Rating algorithms such as **Elo**, **Bradley–Terry**, and **TrueSkill** turn these outcomes into scores and rankings.

A ranking should be understood as a prediction of future match outcomes, not as an absolute truth. Its quality is determined by how well it predicts preferences in new comparisons.

### Challenges of comparative evaluation

1. **Scalability:** the number of model pairs grows quadratically with the number of models. More efficient matching algorithms can prioritize comparisons that reduce the most uncertainty.
2. **Uncertain transitivity:** ranking algorithms often assume that if A is preferred to B and B to C, then A is preferred to C. This may not hold because human preferences are not always transitive and evaluators or prompts differ.
3. **New and private models:** a new model must be compared with existing models and may change the whole ranking. Private models often require teams to collect their own comparisons.
4. **Lack of standardization and quality control:** crowdsourcing captures diverse preferences, but prompts may not reflect real use; evaluators may overlook factual errors or favor responses that are merely more pleasant or even toxic.
5. **Noisy votes:** users may not read both responses or may lack the expertise to compare them. Trained evaluators improve quality control but cost more.

### From relative to absolute performance

Knowing that model B beats model A does not tell us whether B is good enough for an application. A may be poor, both may be poor, or both may be good. A win rate cannot be directly translated into a business task success rate.

Model selection must therefore consider other measures: actual task success, cost, latency, and application constraints. Comparative evaluation helps distinguish models, but does not replace absolute evaluation.

### The future of comparative evaluation

Comparative evaluation is likely to remain useful because humans may find it easier to choose between two answers than to assign precise scores to highly advanced outputs. It captures human preference directly, is less likely to become saturated than fixed benchmarks, and can be relatively difficult to game. It can complement benchmarks in offline evaluation and A/B testing in production.

## 6. Summary and practical implications

The chapter advocates a **systematic, multi-method, risk-aware approach**:

- Start by identifying possible system failures and the criteria that matter for the application.
- Use functional correctness whenever outcomes can be tested objectively.
- Use exact match and lexical or semantic similarity when references are appropriate, while understanding their limitations.
- Use AI judges for subjective criteria or cases without references, but document and version the judge model, prompt, and parameters.
- Supplement automated evaluation with human review, especially in specialized domains and high-risk cases.
- Use comparative evaluation to measure preferences and distinguish models, without confusing it with factual correctness or absolute business performance.
- Track quality, cost, latency, and risk together.

**Key takeaway:** a single metric or public leaderboard does not prove that a model is suitable for a particular use case. Reliable evaluation must be tied to the goals and risks of the real system, reproducible over time, and diverse enough to expose different kinds of failure.

---
*Summary based on Chapter 3, “Evaluation Methodology.” Examples and metric names follow the chapter; no external sources have been added.*
