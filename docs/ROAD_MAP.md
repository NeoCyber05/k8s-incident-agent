# AI-Native  Roadmap

---

## Priority Legend

| Priority | Meaning | Study Time |
|---|---|---|
| **MUST** | Can't compete without it. Study first. | Days 1-3 |
| **SHOULD** | Significant competitive advantage. | Days 4-7 |
| **NICE** | Bonus if time allows. | Days 8+ or skip |

---

## 1. AI Agent Architectures & Patterns

| # | Term | What It Is | Priority | Duong's Level |
|---|---|---|---|---|
| 1 | **AI Agent** | Autonomous system that reasons, plans, acts using tools. Core of AI-native. | MUST | Known |
| 2 | **ReAct** (Reason+Act) | Agent loop: Think → Act → Observe → Think. Most practical pattern. | MUST | Built (VDT 2025) |
| 3 | **Tool Use / Function Calling** | LLM calls external functions (APIs, DBs) via structured schema | MUST | Known |
| 4 | **Agentic Loop** | Continuous cycle: perceive → reason → act → observe until goal | MUST | Known |
| 5 | **State Machine / State Graph** | Finite state machine controlling agent workflow transitions | MUST | LangGraph |
| 6 | **Human-in-the-Loop (HITL)** | Agent pauses for human approval before critical actions | MUST | Built (VDT 2025) |
| 7 | **Chain-of-Thought (CoT)** | Prompting LLM to reason step-by-step | MUST | Known |
| 8 | **Multi-Agent System** | Multiple specialized agents collaborating | SHOULD | Study |
| 9 | **Supervisor Pattern** | One boss agent routes tasks to specialized sub-agents | SHOULD | Study |
| 10 | **Plan-and-Execute** | Agent creates plan first, then executes steps sequentially | SHOULD | Study |
| 11 | **Reflection / Self-Critique** | Agent reviews own output, self-corrects before responding | SHOULD | Study |
| 12 | **Agentic RAG** | Agent decides WHEN and WHAT to retrieve (not always-retrieve) | SHOULD | Study |
| 13 | **Hierarchical Agents** | Multi-level hierarchy (supervisor → leads → workers) | NICE | Low priority |
| 14 | **Corrective RAG (CRAG)** | If docs irrelevant, agent self-corrects query and retries | NICE | Bonus |
| 15 | **Adaptive RAG** | Agent dynamically chooses retrieval strategy by query complexity | NICE | Bonus |

---

## 2. Knowledge Retrieval Paradigms

| # | Term | What It Is | Priority | Duong's Level |
|---|---|---|---|---|
| 1 | **RAG** (Retrieval-Augmented Generation) | Retrieve docs → feed to LLM → ground response in data | MUST | Built (ULNL) |
| 2 | **Hybrid Search** | Combine semantic (vector) + lexical (BM25) for better recall | MUST | Study |
| 3 | **Chunking Strategies** | How to split docs: fixed-size, semantic, recursive, sentence | MUST | Basics known |
| 4 | **CAG** (Cache-Augmented Generation) | Pre-load all knowledge into context window instead of retrieval | SHOULD | Study |
| 5 | **GraphRAG** | Build knowledge graph from docs, retrieve subgraphs for context | SHOULD | Study |
| 6 | **Re-ranking** | After retrieval, cross-encoder re-ranks by relevance | SHOULD | Study |
| 7 | **Contextual Retrieval** | Anthropic's approach: prepend chunk-specific context before embedding | SHOULD | Study |
| 8 | **Multi-Query Retrieval** | LLM generates multiple search queries from one question | SHOULD | Quick to implement |
| 9 | **Parent-Child Retrieval** | Retrieve small chunks for precision, return parent for context | SHOULD | Study |
| 10 | **KAG** (Knowledge-Augmented Generation) | Knowledge graph + LLM for structured entity reasoning | NICE | Concept only |
| 11 | **HyDE** (Hypothetical Document Embeddings) | Generate hypothetical answer, use as search query | NICE | Low priority |


### Decision Tree: When to Use What

```
Corpus < 100K tokens?     → CAG (stuff it in context)
Corpus 100K-1M tokens?    → RAG with hybrid search
Need multi-hop reasoning? → GraphRAG or KAG
Need high precision?      → RAG + re-ranking
Vietnamese content?       → Hybrid search (semantic + keyword for abbreviations)
```

---

## 3. Protocols & Standards

| # | Term | What It Is | Priority | Duong's Level |
|---|---|---|---|---|
| 1 | **MCP** (Model Context Protocol) | Anthropic's protocol connecting agents to tools/data. Standardized interface. | MUST | Built (VDT 2025) |
| 2 | **MCP Server** | Service exposing tools/resources via MCP | MUST | Built |
| 3 | **MCP Client** | Agent side consuming MCP tools | MUST | Known |
| 4 | **OpenAI Function Calling** | OpenAI's tool use: JSON schema → LLM picks function + args | MUST | Study schema |
| 5 | **Claude Tool Use** | Anthropic's native tool calling format | MUST | Study |
| 6 | **Structured Outputs** | Force LLM to output valid JSON matching schema | MUST | Critical |
| 7 | **JSON Mode** | LLM guaranteed valid JSON output | MUST | Simple version |
| 8 | **MCP Resources** | Read-only data sources exposed via MCP | SHOULD | Study |
| 9 | **Gemini Function Calling** | Google's function calling format | SHOULD | Backup LLM |
| 10 | **A2A** (Agent-to-Agent Protocol) | Google's protocol for agent ↔ agent communication | NICE | Awareness only |
| 11 | **MCP Prompts** | Pre-built prompt templates exposed via MCP | NICE | Low priority |

---

## 4. LLM Providers & Models

### Providers

| # | Provider | Key Models | Vietnamese | Cost | Priority |
|---|---|---|---|---|---|
| 1 | **Anthropic** | Claude Sonnet 4, Haiku 4.5 | Good | Medium | MUST (native MCP) |
| 2 | **OpenAI** | GPT-4o, GPT-4o-mini, GPT-4.1 | Very good | Med-High | MUST (fallback) |
| 3 | **Google** | Gemini 2.5 Pro, 2.5 Flash | Good | Low (free tier) | SHOULD |
| 4 | **Open-source** | Llama 3.3, Qwen 2.5, Gemma 3 | Varies | Free (self-host) | NICE |
| 5 | **Ollama** | Local model runner | Varies | Free | SHOULD (offline) |
| 6 | **Groq** | Fast inference for open models | Varies | Free tier | NICE |

### Key LLM Concepts

| # | Term | What It Is | Priority |
|---|---|---|---|
| 1 | **Context Window** | Max tokens model processes (128K-1M+) | MUST |
| 2 | **Streaming** | Get tokens as generated, not wait for full response | MUST |
| 3 | **System Prompt** | Instructions defining agent behavior | MUST |
| 4 | **Temperature** | Randomness (0=deterministic, 1=creative) | MUST |
| 5 | **Few-Shot Prompting** | Examples in prompt to guide output format | MUST |
| 6 | **Rate Limiting** | API call limits per minute/day | MUST |
| 7 | **Fallback / Load Balancing** | Switch providers on failure or rate limit | MUST |
| 8 | **Prompt Caching** | Reuse computation for repeated prompt prefixes | SHOULD |
| 9 | **Token Counting** | Estimate cost and context usage | SHOULD |
| 10 | **Guardrails** | Prevent harmful/off-topic generation | SHOULD |

---

## 5. Agent Frameworks

| # | Framework | Language | Best For | Priority |
|---|---|---|---|---|
| 1 | **LangGraph** | Python | Complex agent workflows: state machines, branching, cycles | MUST (your expertise) |
| 2 | **LangChain** | Python/JS | Tool chains, RAG pipelines, simpler agent patterns | SHOULD (LangGraph base) |
| 3 | **Vercel AI SDK** | TypeScript | Streaming chat UI + tool use in Next.js | SHOULD (if frontend teammate) |
| 4 | **LlamaIndex** | Python | Data indexing, RAG-first applications | NICE |
| 5 | **CrewAI** | Python | Multi-agent teams with roles | NICE |
| 6 | **AutoGen** (Microsoft) | Python | Multi-agent conversations | NICE |
| 7 | **Pydantic AI** | Python | Type-safe agent building | NICE |
| 8 | **Mastra** | TypeScript | JS/TS agent framework | NICE |
| 9 | **Google ADK** | Python | Google-ecosystem agents | NICE |
| 10 | **Agno** (formerly Phidata) | Python | Lightweight agent toolkit | NICE |
| 11 | **Haystack** | Python | Production RAG pipelines | NICE |
| 12 | **Semantic Kernel** | Python/C# | Enterprise AI orchestration | SKIP |

### Low-Code Platforms (Study for Patterns, DON'T Use in Hackathon)

| # | Platform | Use in Hackathon? | Rationale |
|---|---|---|---|
| 1 | **Dify** | NO — study only | All-in-one (agent+RAG+UI). Risk: judges see "configured platform" not "built architecture". Use for learning patterns. |
| 2 | **Langflow** | NO — study only | Visual LangChain builder. Same scoring risk. Good for understanding flow design. |
| 3 | **Flowise** | NO — study only | Similar to Langflow. JS-based. |
| 4 | **n8n** | NO — study only | Workflow automation with AI nodes. Not agent-first. |

### Recommended Stack for Hackathon

```
LangGraph (agent orchestration)
  + LangChain (tools, retrievers)
  + FastAPI (backend API)
  + Chainlit or Streamlit (frontend chat UI)
```

---

## 6. Vector Stores & Embeddings

| # | Component | Options | Priority |
|---|---|---|---|
| 1 | **Embedding Models** | `multilingual-e5-large` (proven), `text-embedding-3-small` (OpenAI), Gemini embedding | MUST |
| 2 | **ChromaDB** | Lightweight vector store, no infra needed, Python native | MUST (your choice) |
| 3 | **BM25 / Keyword Search** | For hybrid search. Libraries: `rank-bm25`, Elasticsearch | SHOULD |
| 4 | **Cross-Encoder Re-rankers** | `ms-marco-MiniLM-L-6-v2`, Cohere Rerank | SHOULD |
| 5 | **Metadata Filtering** | Filter vectors by attributes before similarity search | MUST |
| 6 | **Qdrant** | Better at scale than ChromaDB, REST API | NICE |
| 7 | **FAISS** | Facebook's in-memory vector search. Fast but no persistence. | NICE |
| 8 | **Pinecone** | Cloud vector DB. Fast but paid. | NICE |
| 9 | **Distance Metrics** | Cosine similarity, dot product, Euclidean | Know basics |

---

## 7. Frontend / UI for AI Apps

| # | Term | What It Is | Priority |
|---|---|---|---|
| 1 | **Streamlit** | Python web UI. Fastest for AI demos. Your current choice. | MUST |
| 2 | **Chainlit** | Chat UI specifically for LLM apps. Better UX than Streamlit for chat. Python. | SHOULD (consider!) |
| 3 | **SSE** (Server-Sent Events) | One-way streaming server→client. Simplest streaming. | MUST |
| 4 | **Markdown Rendering** | Display formatted LLM responses (code, tables, lists) | MUST |
| 5 | **Citation/Source Display** | Show which data sources agent used | MUST (scoring) |
| 6 | **Gradio** | Python ML web UI. Better API sharing than Streamlit. | SHOULD (backup) |
| 7 | **Next.js + Vercel AI SDK** | Production chat with streaming. Best quality. Needs React/TS. | NICE (if teammate) |
| 8 | **WebSocket** | Bidirectional real-time communication | NICE (SSE simpler) |

### Chainlit vs Streamlit Decision

| Factor | Streamlit | Chainlit |
|---|---|---|
| Chat UX | Basic (need custom components) | Purpose-built, polished |
| Streaming | Manual implementation | Built-in |
| Multi-turn | Manual state management | Native conversation threading |
| File upload | Built-in | Built-in |
| Deployment | Streamlit Cloud / Docker | Docker |
| Learning curve | Low (you know it) | Low (similar to Streamlit) |
| **Recommendation** | OK for non-chat apps | **Better for AI agent chat** |

---

## 8. Observability, Evaluation & Security

| # | Term | What It Is | Priority |
|---|---|---|---|
| 1 | **Audit Logging** | Log every LLM call: prompt, response, tokens, latency, cost | MUST (required) |
| 2 | **Tracing** | Follow request through agent→tool→LLM→response chain | MUST |
| 3 | **LangSmith** | LangChain's observability platform. Free tier. | SHOULD |
| 4 | **Langfuse** | Open-source LLM observability. Self-hostable. | SHOULD |
| 5 | **LLM Evaluation** | Measure quality: accuracy, relevance, groundedness | SHOULD |
| 6 | **Hallucination Detection** | Check if response grounded in provided context | SHOULD |
| 7 | **Prompt Injection Defense** | Prevent users from hijacking agent via malicious prompts | SHOULD |
| 8 | **PII Masking** | Detect/mask personal data before sending to LLM | SHOULD (banking) |
| 9 | **Token Budget Management** | Track/limit token usage per session/user | SHOULD |

---

## 9. Deployment & Infrastructure

| # | Term | What It Is | Priority |
|---|---|---|---|
| 1 | **Docker / Docker Compose** | Containerize full stack | MUST (known) |
| 2 | **Railway** | One-click deploy from GitHub. Free tier. Fastest live URL. | MUST |
| 3 | **.env management** | `python-dotenv`, never commit secrets | MUST |
| 4 | **Health Check Endpoint** | `/health` for monitoring | MUST |
| 5 | **Render** | Alternative to Railway. Free tier. | SHOULD (backup) |
| 6 | **ngrok / Cloudflare Tunnel** | Expose localhost to internet (emergency) | MUST (last resort) |
| 7 | **Vercel** | Frontend deploy (if Next.js) | NICE |
| 8 | **AWS EC2 / ECS** | Full control cloud | NICE (overkill for hackathon) |
| 9 | **Fly.io** | Edge Docker deployment | NICE |

---

## 10. Vietnamese NLP Specifics

| # | Term | What It Is | Priority |
|---|---|---|---|
| 1 | **Diacritics handling** | "khách hàng" vs "khach hang" — must understand both | MUST |
| 2 | **Banking abbreviations** | KH=khách hàng, RM=Relationship Manager, ĐNCV, CBNV | MUST |
| 3 | **Code-switching** | Users mix Vietnamese + English: "check KYC", "update CRM" | SHOULD |
| 4 | **Vietnamese tokenization** | Multi-syllable words ("khách hàng"=1 word, 2 syllables). Matters for BM25. | SHOULD |
| 5 | **Underthesea** | Vietnamese NLP toolkit (segmentation, POS) | NICE |
| 6 | **VnCoreNLP** | Vietnamese NLP pipeline | NICE |

---

## 11. Hackathon-Specific Concepts

| # | Term | What It Is | Priority |
|---|---|---|---|
| 1 | **AI-Native Architecture** | AI is the CORE product, not a bolt-on. Remove AI → product broken. | MUST |
| 2 | **Architecture Diagram** | Visual: components, data flow, AI placement | MUST |
| 3 | **Demo Script** | Rehearsed 5-min scenario showing best agent capabilities | MUST |
| 4 | **MVP Scoping** | What to build in 48h vs "future work" | MUST |
| 5 | **AI Collaboration Log** | Required: document how you used AI tools during dev | MUST |
| 6 | **Pilot Pathway** | Realistic plan for production deployment post-hackathon | MUST (15% scoring) |
| 7 | **Integration Proposal** | How solution connects to company's real systems | MUST |
| 8 | **100% AI-Native Oath** | All code developed during 48h. No pre-built products. Boilerplate OK. | MUST |

---

## Priority Study Schedule

### Days 1-3 (MUST — Can't compete without)

| Day | Topics | Study Method |
|---|---|---|
| Day 1 | MCP Protocol deep dive, LangGraph state graphs + streaming, Function calling formats (OpenAI/Claude/Gemini) | Read docs + build mini examples |
| Day 2 | RAG hybrid search (semantic+BM25), Structured outputs/JSON mode, Streaming (SSE), Chainlit quick start | Hands-on coding |
| Day 3 | Vietnamese NLP strategy (diacritics, abbreviations), LLM provider benchmarking (test Vietnamese), Audit logging pattern | Test + benchmark |

<!-- ### Days 4-7 (SHOULD — Competitive advantage) -->

| Day | Topics | Study Method |
|---|---|---|
| Day 4 | CAG vs RAG decision, GraphRAG concept, Contextual retrieval | Read papers + try examples |
| Day 5 | Multi-agent / supervisor pattern in LangGraph, Re-ranking | Build mini multi-agent |
| Day 6 | Prompt caching, LangSmith/Langfuse setup, Fallback strategy | Integrate into starter kit |
| Day 7 | Multi-query retrieval, Parent-child retrieval, Token budget management | Add to RAG pipeline |

### Days 8+ (NICE — Bonus if time)

| Topics |
|---|
| KAG / knowledge graphs, A2A protocol, CRAG / Adaptive RAG, CrewAI / AutoGen, HyDE, Ollama offline setup |

---

## Quick Reference: What Judges Actually Score

```
20%  Problem Fit          → Understand domain, use real data
20%  AI-Native Arch       → Agent-first, not CRUD+GPT
15%  Tech Execution       → Clean code, reliability, edge cases
15%  Deployment           → Live URL, production thinking
15%  Feasibility          → Pilot pathway, cost, compliance
15%  Startup Potential     → Business model, market, team
+30% Track Bonus          → Varies (e.g., MCP=15%, CRM depth=10%)
```

