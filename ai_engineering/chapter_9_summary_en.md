# Chapter 9 — Inference Optimization

> **In one sentence:** a model is only useful if it is **fast** enough and **cheap** enough. This chapter explains how to measure both, where slowness comes from, and which techniques reduce it.

---

## 🎯 The core idea

A model that is too slow drives users away. A model that is too expensive is not worth running.

Inference can be optimized at **three levels**:

| Level | What changes | Analogy (archery) |
|---|---|---|
| **Model** | Size, architecture, attention mechanism | Crafting better arrows |
| **Hardware** | More powerful chips | Training a stronger archer |
| **Service** | How requests are served | Improving the bow and shooting conditions |

> 💡 **Model-level** optimization can change output quality. **Service-level** optimization leaves the model untouched, so it shouldn't.

---

## 1. Understanding inference

### Training vs inference

- **Training**: building the model.
- **Inference**: using the model to compute an output from an input.

Unless you train or finetune models, inference is what you care about.

### Inference server and inference service

- The **inference server** hosts the models, has access to the hardware, and executes requests.
- The **inference service** wraps it: it receives, routes, and preprocesses requests.

OpenAI's and Google's APIs **are** inference services. If you host a model yourself, building and optimizing that service is your job.

---

### The two bottlenecks

Optimization means finding the bottleneck and removing it.

| Type | What limits it | Example | Fix |
|---|---|---|---|
| **Compute-bound** | Amount of computation | Breaking encryption | More chips, or chips with more FLOP/s |
| **Memory bandwidth-bound** (often called *memory-bound*) | Speed of moving data between memory and processors | Copying data from CPU to GPU | Chips with higher bandwidth |

> ⚠️ **Terminology trap:** some people use *memory-bound* to mean memory **capacity** (the dreaded OOM, *out of memory*). A capacity problem can often be worked around by splitting the task (e.g., spreading the model across GPU and CPU), and then the real constraint becomes… bandwidth again.

An operation is classified by its **arithmetic intensity** (operations per byte of memory accessed). Tools like NVIDIA Nsight plot this as a **roofline chart**, named for its roof-like shape.

---

### Prefill and decode: two phases, two profiles

For an autoregressive (transformer-based) language model, inference happens in two steps:

```
Prompt ──► [ PREFILL ] ──► 1st token ──► [ DECODE ] ──► token 2 ──► token 3 ──► … ──► <eos>
           input tokens                   one token at a time
           processed in parallel
```

| Phase | What happens | Bottleneck |
|---|---|---|
| **Prefill** | The model processes all input tokens in parallel | **Compute-bound** |
| **Decode** | The model generates one token at a time, reloading weights at each step | **Memory bandwidth-bound** |

👉 Because the two phases have different needs, production systems often **run them on separate machines** (see §5).

> Another example: image generation (Stable Diffusion) is typically compute-bound, while autoregressive LLMs are typically bandwidth-bound.

---

### Online vs batch APIs

| | **Online** | **Batch** |
|---|---|---|
| Optimizes for | Latency | Cost |
| Turnaround | Seconds | Hours |
| Price | Full price | Often **–50%** (Gemini, OpenAI) |
| Use cases | Chatbots, code generation | Synthetic data, periodic reports, onboarding documents, migrating to a new model, personalized newsletters, knowledge base reindexing |

**Streaming mode** returns each token as soon as it is generated, so users wait less before seeing the first word. The downside is that you can't check a response before showing it, although you can still retract it afterwards.

> ⚠️ Don't confuse this with **batch inference in traditional ML**, where predictions are *precomputed* before requests arrive (e.g., recommendations). Foundation model prompts are open-ended and unpredictable, so that kind of precomputation isn't possible.

---

## 2. Performance metrics

### ⏱️ Latency: TTFT and TPOT

| Metric | Meaning | Driven by |
|---|---|---|
| **TTFT** (*Time To First Token*) | Delay before the first token | Prefill phase, input length |
| **TPOT** (*Time Per Output Token*) | Delay between each following token | Decode phase |
| **TBT / ITL** | Variants of TPOT (time between tokens) | — |

**Key formula:**

```
Total latency = TTFT + TPOT × (number of output tokens)
```

**Rules of thumb:**
- A very fast reader reads about 120 ms/token, so a TPOT of about 120 ms (6–8 tokens/s) is enough for most use cases.
- For a chatbot, TTFT should feel instant. For summarizing a long document, users will tolerate some waiting.

**Two subtleties:**

1. **TTFT seen by the model ≠ TTFT seen by the user.** With agents or chain-of-thought, the model first generates a plan and intermediate steps that users never see. Users only see the first token of the final answer, which is why some teams track *time to publish*.
2. **Think in percentiles, not averages.** Example: nine requests around 100 ms and one at 3,000 ms give a misleading average of 390 ms. Look at **p50** (median), then **p90, p95, and p99** to catch outliers.

---

### 📈 Throughput and goodput

- **Throughput**: **output tokens per second** across all users. It can also be expressed as requests per second or per minute (RPS, RPM).
- Input and output tokens are best counted separately, since they have different bottlenecks.

**Throughput directly determines cost.** Worked example:

| Step | Assumption | Cost for 1,000 requests |
|---|---|---|
| Decode | $2/h machine, 100 tokens/s, 200 tokens per request | ≈ $5.56 / 1M tokens → **$1.11** |
| Prefill | $2/h machine, 100 requests/min | **$0.33** |
| **Total** | | **$1.44** |

> ⚖️ **The latency/throughput trade-off:** batching improves throughput but **increases** latency. LinkedIn reports that throughput can double or triple if you accept worse TTFT and TPOT.

**Goodput** corrects for this bias: it counts only the requests per second that **meet the SLO** (*service-level objective*).

> Example: targets of TTFT ≤ 200 ms and TPOT ≤ 100 ms. The service completes 100 requests/min, but only 30 meet the targets. **Goodput is therefore 30 requests/min**.

💡 Because each model has its own tokenizer, comparing throughput in tokens/s is only approximate. **Cost per request** is a better basis for comparison.

---

### 🔋 Utilization: MFU and MBU

**The `nvidia-smi` trap:** its "GPU utilization" measures the **share of time** the GPU is active, not how efficiently it works. A GPU capable of 100 operations/s can report 100% while doing only one.

Two more useful metrics:

| Metric | Definition | Example |
|---|---|---|
| **MFU** (*Model FLOP/s Utilization*) | Observed throughput ÷ theoretical throughput at peak FLOP/s | 20 tokens/s out of a possible 100 → **20%** |
| **MBU** (*Model Bandwidth Utilization*) | Bandwidth used ÷ theoretical bandwidth | 500 GB/s out of 1 TB/s → **50%** |

**Computing MBU for an LLM:**

```
Bandwidth used = parameter count × bytes/param × tokens/s
MBU = bandwidth used / theoretical bandwidth
```

> Example: 7B model in FP16 (2 bytes/param) at 100 tokens/s
> → 7·10⁹ × 2 × 100 = **1.4 TB/s**
> On an A100-80GB (2 TB/s theoretical): MBU = **70%**
>
> 👉 Hence the value of **quantization**: fewer bytes per parameter means less bandwidth consumed.

**Benchmarks:**
- Compute-bound workloads: high MFU, low MBU. Bandwidth-bound workloads: the reverse.
- MFU is higher in training than in inference, and higher in prefill than in decode.
- For training, an MFU **above 50%** is considered good. The PaLM paper reports figures ranging from 21% (GPT-3) to 46% (PaLM).

> 🎯 High utilization is not a goal in itself. What matters is getting work done **faster and cheaper**.

---

## 3. AI accelerators

### A bit of history

- Lack of compute power contributed to the **first AI winter** (1970s).
- **AlexNet (2012)** revived deep learning, partly because it trained on **GPUs**. A couple of GPUs were far more accessible than thousands of CPUs.

### CPU vs GPU

| CPU | GPU |
|---|---|
| A few powerful cores (up to about 64) | Thousands of small cores |
| General purpose, sequential work (OS, I/O) | Parallel work (graphics, ML) |

The heart of ML is **matrix multiplication**: over 90% of FLOPs, and highly parallelizable.

**The landscape:** NVIDIA dominates, alongside AMD, Google TPU, Intel Gaudi, Graphcore IPU, Groq LPU, Cerebras… **Inference-specific chips** are also emerging (AWS Inferentia, Apple Neural Engine, Meta MTIA, Edge TPU), because inference can account for **up to 90% of ML costs** in deployed systems.

---

### The 3 characteristics that matter

#### ① Compute (FLOP/s)
The lower the precision, the more operations a chip can perform. Example with the H100 SXM (with sparsity): TF32 ≈ 989 TFLOP/s, BF16/FP16 ≈ 1,979, **FP8 ≈ 3,958**.

#### ② Memory: size and bandwidth
An accelerator relies on a **memory hierarchy**:

```
        ▲  faster, smaller
        │
   ┌────────────┐   On-chip SRAM      > 10 TB/s     ≤ ~40 MB
   ├────────────┤
   │    HBM     │   GPU memory        256 GB/s – 1.5+ TB/s   24–80 GB
   ├────────────┤
   │  CPU DRAM  │   System memory     25–50 GB/s    16 GB – 1+ TB
   └────────────┘
        │
        ▼  slower, larger
```

Much of GPU optimization is about **making the most of this hierarchy**. PyTorch and TensorFlow offer little control at this level, which is why languages like **CUDA**, **Triton** (OpenAI), and **ROCm** (AMD) are gaining popularity.

#### ③ Power consumption
- An H100 has 80 billion transistors. Running at peak for a year, it uses about **7,000 kWh**, compared with about 10,000 kWh for an average US household.
- Electricity is becoming a **limiting factor** for scaling compute.
- Vendors publish **maximum power draw** or **TDP** (heat to dissipate). Maximum power draw is roughly 1.1–1.5× TDP.

### Choosing an accelerator: 3 questions

1. Can it run my workload? → FLOP/s, memory size, bandwidth
2. How long will it take? → same criteria
3. How much will it cost? → cloud pricing, or purchase price plus electricity

> Compute-bound workload → prioritize FLOP/s. Memory-bound workload → prioritize bandwidth and memory.

---

## 4. Model-level optimization

Autoregressive transformers are expensive for **three reasons**: their **size**, **autoregressive decoding**, and the **attention mechanism**. Each has its own remedies.

### 4.1 Model compression

| Technique | Principle | In practice |
|---|---|---|
| **Quantization** | Lower the precision (32 → 16 → 8 → 4 bits) | ⭐ **By far the most popular**: simple, effective, works on most models. Limit: you can't go below 1 bit. |
| **Distillation** | Train a small model to mimic a large one | Common |
| **Pruning** | Remove nodes, or zero out the least useful parameters (sparsity) | Promising in research (up to –90% non-zero parameters), but rare in practice: hard to do, modest gains, and not all hardware can exploit sparsity |

---

### 4.2 Overcoming the autoregressive decoding bottleneck

**The problem:** an output token costs 2–4× more than an input token. According to Anyscale, **1 output token affects latency as much as 100 input tokens**.

#### 🔮 Speculative decoding

> **Idea:** a small, fast model (the *draft model*) proposes several tokens, and the large model (the *target model*) verifies them **all at once**.

```
1. Draft proposes K tokens             →  t+1, t+2, …, t+K
2. Target verifies them in parallel
3. It keeps the longest accepted run (j tokens) and generates 1 extra token
4. Repeat
   → between 1 and K+1 tokens per round
```

**Why it works:**
- **Verifying** is parallelizable, **generating** isn't. Decoding takes on the profile of prefill.
- Some tokens are easy to predict, even for a small model.
- Since decoding is bandwidth-bound, there are **idle FLOPs** available for verification at no extra cost.

**Results:** for Chinchilla-70B, a 4B draft model cut latency by **more than half** with no quality loss. The technique is built into vLLM, TensorRT-LLM, and llama.cpp.

#### 📋 Inference with reference

> **Idea:** instead of a draft model, **copy spans from the input** as candidate tokens.

Useful when the output heavily reuses the input: questions about a document, code fixes, multi-turn conversations. Reported gain: about **2×**, with no extra model.

#### ⚡ Parallel decoding

> **Idea:** generate several future tokens **simultaneously**, without waiting for the previous one.
> ("the cat sits … **the**": you can guess "the" without knowing whether the word before it will be "on" or "under".)

- **Lookahead decoding**: uses the same decoder and verifies with the Jacobi method (only rejected tokens are regenerated, until everything is consistent).
- **Medusa**: adds multiple decoding heads and picks the best combinations using tree-based attention. NVIDIA reports up to **1.9×** on Llama 3.1.
- Downsides: not intuitive, and sometimes hard to implement.

---

### 4.3 Optimizing the attention mechanism

#### The KV cache

Generating a token requires the **key (K)** and **value (V)** vectors of all previous tokens. Instead of recomputing them every time, you **cache** them.

- It is used **only during inference**: during training, the whole sequence is known in advance.
- Attention computation grows **quadratically** (O(n²)) with sequence length, while the KV cache grows **linearly**.

**KV cache size (unoptimized):**

```
2 × B × S × L × H × M
B = batch size   S = sequence length   L = number of layers
H = model dimension   M = bytes per value
```

> Example Llama 2 13B (40 layers, H = 5,120), batch 32, sequence 2,048, FP16
> → 2 × 32 × 2,048 × 40 × 5,120 × 2 ≈ **54 GB**
>
> At Google, a 500B+ model with batch size 512 reaches **3 TB** of KV cache, 3× the size of its weights.

👉 The KV cache is the main reason **long contexts** are hard.

#### Three families of solutions

**① Redesign attention** (must be done during training or finetuning)

| Technique | Principle | Gain |
|---|---|---|
| **Local windowed attention** | Each token attends only to a nearby window (can be interleaved with global attention) | 1,000-token window on 10,000-token sequences → KV cache **÷10** |
| **Multi-query attention** | All query heads share the same K/V | Large |
| **Grouped-query attention** | K/V shared within groups of heads, a more flexible middle ground | Tunable |
| **Cross-layer attention** | Adjacent layers share the same K/V | 3 layers → **÷3** |

> 📌 Character.AI (180 messages per conversation on average) combined three of these techniques and cut its KV cache by **more than 20×**. Memory is no longer their bottleneck.

**② Manage the KV cache better**
- **PagedAttention** (vLLM): splits the cache into non-contiguous blocks, reducing fragmentation.
- KV cache quantization, adaptive compression, selective caching.

**③ Write attention kernels**
- **FlashAttention**: fuses several operations into a single kernel. FlashAttention-3 targets the H100.

---

### 4.4 Kernels and compilers

A **kernel** is a piece of code optimized for specific hardware, written in CUDA, Triton, or ROCm. Writing one is demanding and requires a good grasp of the memory hierarchy.

**4 classic techniques:**

| Technique | Principle |
|---|---|
| **Vectorization** | Process several contiguous elements in memory at once |
| **Parallelization** | Split data into independent chunks processed on several cores |
| **Loop tiling** | Reorder data access to fit the hardware's cache (hardware-specific) |
| **Operator fusion** | Merge several operations to avoid redundant reads/writes (requires good knowledge of the model) |

**Compiler:** it "lowers" model code into the hardware's language, replacing operations with specialized kernels where possible. Examples: `torch.compile`, XLA/OpenXLA, TensorRT, Apache TVM, MLIR.

> 📌 **PyTorch case study (Llama-7B on A100):** `torch.compile`, then INT8 quantization, then INT4, then speculative decoding. Each step clearly raises throughput, but the impact on quality isn't measured.

---

## 5. Service-level optimization

**Goal:** allocate fixed resources (compute and memory) as well as possible across variable requests. These techniques **don't modify the model**.

### 5.1 Batching 🚌

> Processing each request alone is like everyone driving their own car. Batching is taking the bus: it carries more people, at the cost of a sometimes longer trip.

| Type | How it works | Analogy | Limitation |
|---|---|---|---|
| **Static** | Waits until the batch is full | The bus leaves when every seat is taken | The first request waits for the last |
| **Dynamic** | Leaves when the batch is full **or** a maximum time has passed | The bus leaves on schedule or when full | Batches may be incomplete, wasting compute |
| **Continuous** (*in-flight*) | Each finished response is returned immediately and replaced by a new request | The bus drops off one passenger and picks up another right away | ✅ The best option for LLMs (Orca paper) |

---

### 5.2 Decoupling prefill and decode

Prefill (compute-bound) and decode (bandwidth-bound) **get in each other's way** on a shared GPU: a new prefill takes compute from ongoing decodes, which hurts their TPOT.

👉 **Solution:** separate instances for each phase (DistServe, *Inference Without Interference*). Transferring state between instances stays cheap with NVLink.

**Indicative prefill:decode ratio:**
- Long inputs and TTFT as the priority → **2:1 to 4:1**
- Short inputs and TPOT as the priority → **1:2 to 1:1**

---

### 5.3 Prompt caching (a.k.a. context/prefix cache)

> **Idea:** segments shared by many prompts (system prompt, long document, conversation history) are processed **only once**.

> Example: a 1,000-token system prompt and 1M calls per day add up to about **1 billion tokens** you avoid reprocessing every day.

**Gains reported by Anthropic:**

| Use case | TTFT without cache | TTFT with cache | Cost reduction |
|---|---|---|---|
| Chat with a book (100k tokens) | 11.5 s | 2.4 s (–79%) | –90% |
| Many-shot prompting (10k tokens) | 1.6 s | 1.1 s (–31%) | –86% |
| 10-turn conversation | ~10 s | ~2.5 s (–75%) | –53% |

The cache takes up memory. If your API doesn't offer it, implementing it takes real engineering effort.

---

### 5.4 Parallelism

| Strategy | Principle | Advantage | Drawback |
|---|---|---|---|
| **Replica parallelism** | Several copies of the model | Simple, more concurrent requests | More chips. Fitting models of various sizes onto various GPUs is a *bin-packing* problem |
| **Tensor parallelism** (intra-operator) | Split an operation's tensors across several GPUs | Serves models that are too big **and** reduces latency | Communication overhead |
| **Pipeline parallelism** | Each GPU runs a subset of layers, with micro-batches | Serves large models | **Increases** latency, so mostly used for training |
| **Context parallelism** | Split the input sequence across machines | Long contexts | Less common |
| **Sequence parallelism** | Spread operators across machines (attention on one, feedforward on another) | Long contexts | Less common |

---

## 6. 🧭 Key takeaways

### The 4 most impactful techniques across use cases

1. **Quantization**: works on almost every model
2. **Tensor parallelism**: reduces latency and makes it possible to serve large models
3. **Replica parallelism**: simple to implement
4. **Attention optimization**: speeds up transformers significantly

### Which technique for which need?

| If your workload… | Consider… |
|---|---|
| has long contexts | KV cache management, local attention or GQA |
| repeats long prefixes (system prompt, documents, multi-turn) | Prompt caching |
| needs minimal latency | More replicas, tensor parallelism |
| needs minimal cost | Batch API, batching, quantization |
| is slow at generation | Speculative decoding, inference with reference |
| runs on your own infrastructure | Continuous batching, prefill/decode disaggregation, compiled kernels |

### The common thread

```
Measure (TTFT, TPOT, goodput, MFU/MBU)
   ↓
Identify the bottleneck (compute or bandwidth? prefill or decode?)
   ↓
Pick the right level (model, hardware, or service)
   ↓
Always trade off latency, cost, and quality
```

> 💬 Even if you use an API that already applies these optimizations, understanding them helps you **evaluate and compare** providers, and **diagnose** your own latency and cost problems.
