# Chapter 2 — Understanding Foundation Models

## Overview

You do not need to know how to train a foundation model from scratch to build applications with one. However, understanding the main design choices helps you select an appropriate model, anticipate its limitations, and use it effectively.

A foundation model’s capabilities and behavior are shaped mainly by four factors:

1. its training data;
2. its architecture and size;
3. its post-training process, which aims to align it with human preferences;
4. its sampling strategy, which determines how it generates responses.

The chapter’s central message is that foundation models are powerful but probabilistic. AI engineering must account for this uncertainty and introduce systematic ways to detect and mitigate failures.

---

## 1. Training data shapes model capabilities

A model learns from the data it is given. Its capabilities are therefore constrained by the coverage, quality, and representativeness of that data.

### More data does not always mean better data

Large models are often trained on massive web corpora such as Common Crawl and its subset C4. These sources are readily available at scale, but they may contain misinformation, bias, propaganda, and low-quality content.

Heuristic filters can remove some noise, but they cannot guarantee a reliable dataset. Simply using available data may produce a model that performs well on topics represented in its training set while performing poorly on the task an application actually needs.

**Key implication:** a smaller, carefully curated dataset can be more valuable than a much larger, low-quality one. The chapter gives the example of a 1.3-billion-parameter coding model trained on 7 billion tokens of high-quality code data that outperformed much larger models on several coding benchmarks.

### Multilingual models and data imbalance

English is heavily overrepresented in web data. Some languages spoken by hundreds of millions of people are barely represented in common training corpora.

This imbalance contributes to performance gaps across languages. It is not the only factor: linguistic structure and cultural context can also make a language more difficult for a model to learn.

Translating every query into English and translating the answer back is not a complete solution:
- the translation model may itself struggle with an under-represented language;
- translation can remove cultural or interpersonal nuances;
- model quality and safety behavior may differ across languages;
- tokenization can require many more tokens in some languages, increasing inference latency and cost.

Language-specific models can help address these limitations.

### General-purpose versus domain-specific models

A general-purpose model can cover many topics, but that does not mean it can perform specialized tasks reliably. Fields such as drug discovery and cancer screening depend on specific data that may be expensive, sensitive, or unavailable on the public web.

Such applications may require carefully curated domain datasets and a model trained or fine-tuned on them. The chapter mentions AlphaFold, BioNeMo, and Med-PaLM2 as examples related to biology and medicine.

**Takeaway:** evaluating a model on general benchmarks is not enough. Check whether it performs well on the actual languages, domains, and tasks required by the application.

---

## 2. Model architecture: why Transformers dominate

### From RNN/seq2seq to Transformers

Seq2seq architectures used recurrent neural networks (RNNs) in an encoder-decoder structure. Tokens were processed sequentially, and the decoder relied in part on a final hidden state summarizing the input. This could limit output quality, especially for long inputs.

Transformers introduced two major improvements:
- **Attention** lets each generated token take relevant input tokens and previously generated tokens into account.
- **Parallel input processing** removes the sequential input-processing bottleneck found in RNNs.

Autoregressive Transformer inference still has two stages:

1. **Prefill:** input tokens are processed in parallel and intermediate states, including keys and values, are computed.
2. **Decode:** output tokens are generated sequentially, one at a time.

Decoding therefore remains an important source of latency.

### The attention mechanism: Query, Key, and Value

The attention mechanism uses three vectors for each token:
- **Query (Q):** what the model is looking for at the current step;
- **Key (K):** a representation used to assess the relevance of a previous token;
- **Value (V):** the information carried by that token.

The model compares Queries with Keys to calculate attention scores, then combines Values according to those scores. Multi-head attention performs several types of attention in parallel.

A Transformer block generally contains:
- an attention module;
- a feed-forward network, or MLP, which applies nonlinear transformations.

Embedding layers convert tokens and their positions into vectors before the Transformer blocks. An output layer then maps the resulting representations to token probabilities.

Longer contexts have a cost: more tokens mean more keys and values to compute and store. This contributes to the difficulty of supporting very long sequences.

### Alternatives to Transformers

The chapter introduces several alternatives:
- **RWKV:** an RNN-style architecture designed to support parallelized training;
- **SSMs (State Space Models):** a family of models studied for long-sequence processing;
- **Mamba:** an SSM whose inference computation scales linearly with sequence length, according to the work discussed;
- **Jamba:** a hybrid architecture combining Transformer and Mamba blocks.

These approaches are promising, but replacing Transformers requires demonstrating better performance at meaningful scale, on relevant hardware, and for real workloads.

---

## 3. Model size, training data, and compute cost

Parameter count is a common proxy for model capacity. Within the same model family and generation, a larger model can generally learn more. However, size alone does not determine quality.

Three measurements help describe a model’s scale:

| Measurement | What it indicates |
|---|---|
| Number of parameters | The model’s potential capacity |
| Number of training tokens | The volume of data the model has learned from |
| FLOPs | The amount of computation required, particularly for training |

Inference memory depends in part on parameter count and numerical precision. Actual cost also depends on architecture, sparsity, hardware, and hardware utilization.

### Dense models and Mixture of Experts

In a dense model, most parameters are used to process each token. In a *Mixture of Experts* (MoE) model, parameters are divided among experts, but only a subset is activated for each token.

An MoE can therefore have a large total parameter count while activating only part of its parameters at each step. The number of active parameters matters when estimating cost and speed.

### The Chinchilla scaling law

The chapter presents the Chinchilla scaling law: in the studied setting of dense models trained primarily on human-generated data, the optimal number of training tokens is approximately **20 times the number of model parameters**.

Example: a 3-billion-parameter model would require roughly 60 billion training tokens under this framework.

This rule helps allocate a compute budget between model size and dataset size. It is not a universal law: sparse models, synthetic data, and non-trivial data acquisition costs complicate its application.

### Bigger is not always better in production

A larger model may provide better quality, but it is also more expensive and harder to deploy. A smaller model may be preferable when its quality/cost/latency trade-off is better for the application.

Performance improvements also become increasingly expensive near high accuracy levels. Further reducing the error rate may require substantially more data, compute, or energy.

The chapter identifies two major scaling bottlenecks:
- **Data:** available web corpora are finite, increasingly restricted by terms of service, and populated with AI-generated content.
- **Electricity:** training and running models require substantial energy infrastructure.

It also discusses concerns that recursively training models on AI-generated content could reduce model diversity or quality.

---

## 4. Post-training: making models useful and acceptable

Pre-training teaches a model to predict the next token from large datasets. It creates a capable model, but not necessarily one that is conversational, reliable, or aligned with user expectations.

Post-training aims to turn that capability into more useful behavior. The chapter describes two main stages.

### Supervised Fine-Tuning (SFT)

SFT trains a model on examples of **(instruction, response)** pairs written or reviewed by annotators.

The goal is to demonstrate how the model should respond to different requests, such as question answering, summarization, and translation. In essence, this is learning by demonstration.

The quality of annotators and examples is critical. Producing a reference answer can require substantial expertise and time. Volunteer datasets or heuristic approaches may be cheaper, but can introduce more bias and quality issues.

### Preference Fine-Tuning and RLHF

SFT teaches a model how to converse, but does not fully specify which responses it should prefer in sensitive or ambiguous situations.

Preference alignment attempts to teach the model what people consider a good response. Human preferences, however, vary across individuals, cultures, and contexts; there may be no single universal human preference.

**RLHF (Reinforcement Learning from Human Feedback)** has two main stages:

1. Train a **reward model** using comparisons between responses (a preferred response and a less-preferred response).
2. Optimize the language model to produce responses that receive higher scores from the reward model, often using an algorithm such as PPO.

The chapter also discusses:
- **DPO (Direct Preference Optimization),** which can reduce the complexity of the RLHF process;
- **RLAIF,** which uses AI-generated feedback.

These methods often improve results over SFT alone, but they do not guarantee perfect alignment. Human judgments can disagree, and optimizing one preference can sometimes harm another property, such as factual accuracy.

The chapter also mentions the *best of N* strategy: generate several responses and select the one with the highest reward-model score, without necessarily changing the main model’s weights.

---

## 5. Sampling: how a model chooses its responses

At each generation step, a language model computes scores (*logits*) for possible next tokens. A softmax function converts these scores into a probability distribution. The sampling process then selects the next token.

This makes generation probabilistic: the same input can produce different outputs.

### Main sampling strategies

- **Greedy sampling:** always select the most likely token. It is predictable but can produce repetitive or uncreative responses.
- **Temperature:** adjusts the distribution before softmax. Lower temperature favors the most likely tokens and makes output more predictable; higher temperature gives less likely tokens a greater chance, with a higher risk of incoherence.
- **Top-k:** retain only the *k* most likely tokens before sampling. A smaller *k* makes output more predictable.
- **Top-p (nucleus sampling):** retain the smallest set of tokens whose cumulative probability reaches the *p* threshold. The number of candidate tokens changes with the context.
- **Min-p:** exclude tokens whose probability is below a specified threshold.

The right settings depend on the use case: creativity, stability, precision, or required output format. Parameters should be tested on representative examples rather than assumed to work universally.

### Stopping conditions

Generation can be limited by a maximum token count or by stop tokens/words. This helps control latency and cost. Stopping too early, however, can truncate a response or produce incomplete and invalid JSON.

### Test-time compute: generating multiple responses

Instead of generating one response, a system can generate several and select the best one. Possible strategies include:
- selecting the response with the highest average token probability;
- using a reward model or verifier;
- selecting the most frequent answer (*self-consistency*);
- applying application-specific rules, such as selecting a valid SQL query.

This approach can significantly improve results, sometimes by more than a substantial increase in model size for certain problems. However, it increases cost and potentially latency. Its value depends on output diversity, model robustness, and the quality of the selection mechanism.

### Constraining output formats

The chapter distinguishes between:
- **soft constraints**, expressed through prompts and instructions;
- **hard constraints**, which explicitly restrict the allowed tokens or structures.

Simply asking a model to “respond in JSON” does not always guarantee valid JSON. Stronger generation constraints, validation, and potentially repair attempts are needed. The chapter also discusses learning a format through fine-tuning or using a classification head for certain output formats.

---

## 6. Probabilistic behavior: inconsistency and hallucinations

Probabilistic generation is both a strength and a weakness:
- it supports exploration and creativity;
- it can produce different answers to the same question;
- it can produce false claims stated with confidence.

### Inconsistency

The chapter identifies two scenarios:

1. The same input produces different responses.
2. A small change in the input leads to a major change in the response.

To reduce the first type of inconsistency, systems can cache responses and fix sampling parameters and the random seed when the provider allows it. This still does not guarantee perfect reproducibility: hardware and infrastructure can also affect outputs.

The second type requires, among other things, better-designed prompts and appropriate memory/context systems.

### Hallucinations

A hallucination is a response that is not grounded in facts. The chapter presents two complementary hypotheses:

1. **Self-delusion:** the model does not sufficiently distinguish information supplied in the prompt from tokens it generated itself. An initial mistake can become the basis for a chain of further false claims (*snowballing hallucinations*).
2. **Mismatch between the model’s knowledge and the annotators’ knowledge:** during SFT, the model may learn to reproduce an answer that relies on knowledge the annotator has but the model does not.

Possible mitigation techniques discussed include:
- more explicitly distinguishing supplied observations from generated actions;
- including factual and counterfactual signals in training data;
- asking the model to provide or retrieve sources for its claims;
- penalizing fabricated answers more strongly in the reward mechanism;
- encouraging the model to acknowledge uncertainty;
- requesting concise answers when appropriate.

None of these techniques eliminates hallucinations on its own. Detecting and measuring them is a separate evaluation challenge, covered in later chapters.

---

## 7. Practical implications for AI engineering

The chapter suggests several design principles:

1. **Select models for the actual use case.** Consider language, domain, tasks, data constraints, and relevant benchmarks.
2. **Assess data quality and relevance.** A large volume of data does not necessarily compensate for poor quality or inadequate coverage.
3. **Balance quality, cost, and latency.** Model size is only one factor; active parameters, context length, and the number of generations also matter.
4. **Understand generation settings.** Temperature, top-k, top-p, and stopping conditions directly affect behavior and cost.
5. **Do not trust an answer just because it sounds convincing.** Plan for sources, verification, validators, and human oversight according to the risk level.
6. **Treat outputs as probabilistic.** Build repeatable evaluations, test input variations, and measure regressions.
7. **Establish an evaluation pipeline.** The chapter concludes that evaluation is the first step toward systematic AI engineering, helping detect failures and unexpected changes.

## Conclusion

Understanding a foundation model involves more than knowing its parameter count or architecture. Its capabilities emerge from its data, structure, training process, and generation strategy. Building reliable applications requires accounting for language and domain limitations, managing cost/performance trade-offs, and designing systems around the probabilistic nature of model outputs.

*Summary based on Chapter 2, “Understanding Foundation Models.” Examples and figures are those reported in the chapter and are not an update on the current state of models.*
