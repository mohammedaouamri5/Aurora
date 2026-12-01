# Aurora — Goals, Architecture, and Development Workflow

## 1. Overview

Aurora is a Jarvis-like personal AI assistant.

The current focus is:

* Assistant/conversation functionality.
* Persistent personal memory.
* File understanding and retrieval.
* Voice interaction.
* A clean architecture that allows individual providers and components to be replaced without rewriting the core conversation system.

Aurora should eventually be able to:

* Have conversations with the user.
* Remember information the user explicitly provides.
* Retrieve relevant memories during future conversations.
* Process files uploaded by the user.
* Extract, chunk, embed, and retrieve information from files.
* Accept voice input through Speech-to-Text (STT).
* Generate voice responses through Text-to-Speech (TTS).
* Allow the user to browse and manage their files.
* Allow the user to browse and manage their memories.

The project is under active development.

Some components described in this document are **current implementations**, while others are **architectural goals or future capabilities**.

The existing codebase is always the source of truth.

If this document conflicts with the actual implementation, inspect the code and follow the actual implementation rather than assuming that the architecture described here already exists.

---

# 2. Current Implementation

The current system includes some or all of the following:

* LLM-based conversations.
* Ollama as an LLM provider.
* Qdrant for vector storage.
* File processing.
* OCR.
* File chunking.
* Embedding and storing file chunks in Qdrant.
* Conversation handling.
* Whisper for Speech-to-Text.
* Kokoro for Text-to-Speech.

The exact implementation and boundaries must be determined by inspecting the source code.

Do not assume that the architectural gateways or service boundaries described in this document already exist.

Graphify is available in the project and should be used to understand the actual dependency structure.

When analyzing Aurora, prefer the following sources of truth, in order:

1. Actual source code.
2. Graphify dependency information.
3. Existing tests and interfaces.
4. This document.

Do not implement something simply because it is described here as a goal.

---

# 3. Long-Term Architecture

The intended architecture contains the following major components:

1. Go API Gateway.
2. Conversation Service.
3. LLM Gateway.
4. Memory Service.
5. File/Document Service.
6. STT Gateway.
7. TTS Gateway.

Conceptually:

```text
                              Clients
                                 |
                                 v
                    +-------------------------+
                    |     Go API Gateway      |
                    |                         |
                    | JWT Authentication      |
                    | Authorization           |
                    | Routing                 |
                    | Load Balancing          |
                    +------------+------------+
                                 |
              +------------------+------------------+
              |          |          |       |       |
              v          v          v       v       v
       Conversation    File      Memory   STT     TTS
        Service      Service    Service Gateway Gateway
              |          |          |
              |          |          |
              |          v          v
              |      File data   Qdrant
              |      + Qdrant    memories
              |        files
              |
              v
         LLM Gateway
              |
       +------+------+------+
       |      |      |      |
       v      v      v      v
    Ollama  vLLM  llama.cpp  LM Studio
```

This is a target architecture.

It does not mean that all components currently exist as independent services.

Before extracting or creating a service, inspect the actual implementation and Graphify dependency graph.

---

# 4. Go API Gateway

Aurora should have a dedicated API Gateway written in **Go**.

The API Gateway is the public entry point for Aurora.

External clients should communicate with Aurora through the API Gateway rather than directly accessing internal services.

The API Gateway is not primarily a load balancer.

Its primary role is to provide a stable external API boundary.

Load balancing is one of its responsibilities when multiple service instances exist.

Conceptually:

```text
Client
  |
  v
Go API Gateway
  |
  +-- JWT Authentication
  +-- Authorization
  +-- Request validation
  +-- Routing
  +-- Rate limiting
  +-- Request IDs
  +-- Logging
  +-- Load balancing
  |
  v
Internal Aurora Services
```

---

# 5. JWT Authentication

Aurora will use **JSON Web Tokens (JWT)** for client authentication.

The Go API Gateway is the first Aurora component that receives an external request.

The gateway must validate the JWT before forwarding an authenticated request to an internal service.

Conceptually:

```text
Client
  |
  | Authorization: Bearer <JWT>
  v
Go API Gateway
  |
  +-- Validate JWT
  |
  +-- Extract user identity
  |
  +-- Extract relevant claims
  |
  +-- Perform gateway-level authorization
  |
  v
Internal Service
```

The gateway should reject requests with:

* Missing authentication.
* Invalid JWTs.
* Expired JWTs.
* Invalid signatures.
* Invalid required claims.
* Tokens that do not satisfy the configured authentication requirements.

The exact JWT signing algorithm, key management, issuer, audience, and claim structure should be determined during implementation.

Do not invent authentication details if the project already has an authentication implementation.

---

# 6. User Identity

The authenticated user's identity should come from the validated JWT.

For example:

```json
{
  "sub": "user-id",
  "iss": "aurora-auth",
  "aud": "aurora-api",
  "exp": 0000000000
}
```

This is only an example.

The actual JWT structure must be determined during implementation.

The `sub` claim should normally represent the authenticated user's stable identifier.

The API Gateway should make the authenticated identity available to internal services through a trusted mechanism.

Internal services must not trust an arbitrary user ID supplied directly by the client.

---

# 7. Authentication vs Authorization

Authentication answers:

> Who is making this request?

Authorization answers:

> Is this user allowed to perform this operation?

The API Gateway should handle coarse-grained authorization.

Domain-specific authorization should remain inside the owning service.

For example:

```text
Client
  |
  v
Go API Gateway
  |
  +-- Validate JWT
  |
  v
File Service
  |
  +-- Verify resource ownership
  |
  v
File operation
```

The File Service must ultimately verify that the requested file belongs to, or is accessible by, the authenticated user.

The Memory Service must perform the equivalent check for memories.

The Conversation Service must perform the equivalent check for conversations.

The gateway should not become the single location containing every domain authorization rule.

---

# 8. API Gateway Responsibilities

The Go API Gateway is responsible for:

* Being the public API entry point.
* JWT authentication.
* Coarse-grained authorization.
* Request validation at the API boundary.
* Routing requests.
* Load balancing.
* Rate limiting when required.
* Request IDs and correlation IDs.
* API-level logging.
* API versioning.
* Normalizing external errors.
* Protecting internal services from direct external access.

The gateway should NOT contain business logic belonging to other services.

It should not contain:

* Memory extraction.
* File parsing.
* OCR.
* Embedding.
* Qdrant business logic.
* Conversation context construction.
* LLM provider logic.
* Whisper implementation.
* Kokoro implementation.

The gateway should primarily answer:

> Who is making this request, is the request allowed to enter the system, and where should it go?

The destination service should answer:

> What does this operation mean and how should it be performed?

---

# 9. API Routing

The gateway should expose a stable external API while allowing the internal architecture to evolve.

Conceptually:

```text
/api/v1/conversations/*
        |
        v
Conversation Service


/api/v1/files/*
        |
        v
File Service


/api/v1/memories/*
        |
        v
Memory Service


/api/v1/audio/stt/*
        |
        v
STT Gateway


/api/v1/audio/tts/*
        |
        v
TTS Gateway
```

These are examples of possible routes, not finalized APIs.

Do not implement them simply because they appear here.

Inspect the existing application and determine the appropriate public API.

---

# 10. Conversation Service

The Conversation Service is responsible for the conversation domain.

Its responsibilities include:

* Conversations.
* Messages.
* Conversation state.
* Conversation metadata.
* Associated file IDs.
* Coordinating relevant context retrieval.
* Constructing the context sent to the LLM.
* Coordinating the conversation request/response flow.

A conversation may contain references to uploaded files.

Conceptually:

```json
{
  "conversation_id": "...",
  "file_ids": [
    "...",
    "..."
  ],
  "messages": []
}
```

The Conversation Service should store file references such as file IDs rather than owning the complete contents of uploaded files.

The File Service owns uploaded files and their searchable content.

The Conversation Service should not directly depend on:

* Ollama.
* vLLM.
* llama.cpp.
* LM Studio.
* Whisper.
* Kokoro.
* Qdrant collections.

Those dependencies should be hidden behind the appropriate gateway or service.

---

# 11. LLM Gateway

Aurora should eventually support multiple LLM backends.

Potential providers include:

* Ollama.
* vLLM.
* llama.cpp.
* LM Studio.

The Conversation Service should communicate with an LLM Gateway rather than directly with a specific provider.

Conceptually:

```text
Conversation Service
        |
        v
   LLM Gateway
        |
   +----+----+---------+
   |    |    |         |
   v    v    v         v
Ollama vLLM llama.cpp LM Studio
```

The LLM Gateway is responsible for:

* Provider selection.
* Model selection.
* Provider configuration.
* Request formatting.
* Streaming.
* Provider-specific behavior.
* Connection management.
* Error handling.

Do not assume all of these capabilities are currently implemented.

Inspect the code first.

---

# 12. File / Document Service

The File Service owns uploaded files and their searchable content.

Its responsibilities include:

* File storage.
* File metadata.
* File parsing.
* OCR.
* Chunking.
* Embedding.
* Storing file vectors.
* File retrieval.
* File management.

## File Ingestion

The intended ingestion pipeline is:

```text
File
 |
 v
Detect / Parse
 |
 v
OCR if necessary
 |
 v
Chunk
 |
 v
Embedding
 |
 v
Qdrant files collection
```

The File Service owns the resulting file data and searchable chunks.

## File Retrieval

The Conversation Service can ask the File Service for relevant chunks.

Conceptually:

```text
POST /files/retrieve
```

Input may include:

* Conversation ID.
* Relevant file IDs.
* Latest user message.

The File Service searches only the relevant files and returns relevant chunks.

Example:

```json
{
  "chunks": [
    {
      "file_id": "...",
      "chunk_id": "...",
      "text": "...",
      "score": 0.92
    }
  ]
}
```

The File Service should return relevant chunks rather than entire documents whenever possible.

Do not assume this API already exists.

---

# 13. Memory Service

The Memory Service owns Aurora's long-term personal memory.

Its primary responsibilities are:

1. Memory extraction.
2. Memory storage.
3. Memory retrieval.
4. Memory management.

## Memory Extraction

When the user sends a message, the Memory Service can determine whether the message contains information worth remembering.

Conceptually:

```text
User message
     |
     v
Memory Service
     |
     v
Extract useful memory
     |
     v
Embedding
     |
     v
Qdrant memories collection
```

Important:

Do not automatically treat everything generated by the assistant as a fact about the user.

User-provided information and assistant-generated information must be treated differently.

## Memory Retrieval

When a new message arrives, the Conversation Service can ask the Memory Service for relevant memories.

Input may include:

* Latest user message.
* Relevant conversation information.
* Other context required by the implementation.

Output may include:

* Relevant memories.
* Relevance scores.
* Memory identifiers.
* Metadata.

The Memory Service owns the Qdrant memory collection.

---

# 14. Qdrant Ownership

Aurora intends to use separate Qdrant collections for different types of persistent information.

At minimum:

```text
Qdrant
 |
 +-- memories
 |
 +-- files
```

Ownership:

```text
Memory Service
      |
      v
Qdrant memories collection
```

and:

```text
File Service
      |
      v
Qdrant files collection
```

The Conversation Service should NOT directly manipulate these collections.

The API Gateway should NOT directly manipulate these collections.

The client should NEVER directly access Qdrant.

Each service owns the data associated with its domain.

---

# 15. STT Gateway

Aurora supports voice input.

The current STT implementation uses **Whisper**.

The Conversation Service should not directly depend on Whisper.

Instead, Aurora should use an STT Gateway.

Conceptually:

```text
User voice input
       |
       v
  STT Gateway
       |
       v
    Whisper
       |
       v
Transcribed text
       |
       v
Conversation Service
```

The STT Gateway is responsible for:

* Receiving audio.
* Validating audio.
* Audio preprocessing when necessary.
* Provider selection.
* Model selection.
* Provider configuration.
* Transcription.
* Provider-specific behavior.
* Error handling.

A conceptual API could be:

```text
POST /stt/transcribe
```

Input may include:

* Audio.
* Optional language.
* Optional configuration.

Output may contain:

```json
{
  "text": "...",
  "language": "...",
  "metadata": {}
}
```

This API is only conceptual.

Inspect the existing implementation before defining the final interface.

Future STT providers should be replaceable without requiring changes to the Conversation Service.

---

# 16. TTS Gateway

Aurora supports voice output.

The current TTS implementation uses **Kokoro**.

The Conversation Service should not directly depend on Kokoro.

Instead, Aurora should use a TTS Gateway.

Conceptually:

```text
Conversation response
       |
       v
  TTS Gateway
       |
       v
     Kokoro
       |
       v
   Audio output
       |
       v
      User
```

The TTS Gateway is responsible for:

* Receiving text.
* Voice selection.
* Provider selection.
* Model selection.
* Provider configuration.
* Speech generation.
* Streaming when supported.
* Provider-specific behavior.
* Error handling.

A conceptual API could be:

```text
POST /tts/synthesize
```

Input may include:

* Text.
* Voice.
* Optional configuration.

Output:

* Generated audio.
* Relevant metadata.

This API is only conceptual.

Inspect the existing implementation before defining the final interface.

Future TTS providers should be replaceable without requiring changes to the Conversation Service.

---

# 17. Voice Conversation Flow

Voice interaction should use the same Conversation Service as normal text interaction.

Voice should NOT create a separate conversation architecture.

The intended flow is:

```text
User speaks
    |
    v
STT Gateway
    |
    v
Transcribed text
    |
    v
Conversation Service
    |
    +----------------------+
    |                      |
    v                      v
Memory Service        File Service
    |                      |
    v                      v
Relevant memories    Relevant chunks
    |                      |
    +----------+-----------+
               |
               v
        Context Builder
               |
               v
          LLM Gateway
               |
               v
          Text response
               |
               v
          TTS Gateway
               |
               v
          Audio response
               |
               v
              User
```

The important distinction is:

**STT happens before normal conversation processing.**

**TTS happens after the Conversation Service receives the LLM response.**

The Conversation Service should primarily operate on text and structured conversation data.

---

# 18. Text and Voice Use the Same Conversation Pipeline

Text input:

```text
User text
   |
   v
Conversation Service
   |
   v
Memory / File retrieval
   |
   v
LLM Gateway
   |
   v
Text response
```

Voice input:

```text
User audio
   |
   v
STT Gateway
   |
   v
Text
   |
   v
Conversation Service
   |
   v
Memory / File retrieval
   |
   v
LLM Gateway
   |
   v
Text response
   |
   v
TTS Gateway
   |
   v
Audio
```

Both paths should converge on the same Conversation Service.

This prevents voice-specific logic from being duplicated inside the conversation system.

---

# 19. Message Processing Flow

The intended normal conversation flow is:

```text
User sends message
         |
         v
Conversation Service
         |
         +----------------------+
         |                      |
         v                      v
  Memory Service          File Service
         |                      |
         v                      v
  Relevant memories       Relevant chunks
         |                      |
         +----------+-----------+
                    |
                    v
             Context Builder
                    |
                    v
               LLM Gateway
                    |
                    v
               LLM response
                    |
                    v
          Post-processing /
             validation
                    |
                    v
              Conversation
```

Memory retrieval and file retrieval should be performed concurrently when possible because they are independent operations.

The Conversation Service combines the results into the context sent to the LLM.

For voice requests, STT occurs before this flow.

For voice responses, TTS occurs after the LLM response.

---

# 20. Important Architectural Distinctions

Do not confuse the following concepts.

## Conversation History

What was said during a particular conversation.

## Long-Term Memory

Information Aurora has decided is useful to remember about the user.

## Files

External information supplied by the user through uploaded documents, images, or other supported files.

## Voice Input

Audio supplied by the user that must be converted into text before normal conversation processing.

## Voice Output

Audio generated from the assistant's text response.

These concepts should remain separate even though they may contribute to the same user interaction.

---

# 21. Future File Management

Aurora will eventually provide a client-facing interface for browsing and managing files.

The user should eventually be able to:

* Browse files.
* Search files.
* View file metadata.
* Open files when supported.
* Inspect file contents or chunks when appropriate.
* Upload files.
* Delete files.
* Rename files.
* Organize files.
* View processing status.

The client should access these capabilities through the Go API Gateway.

Conceptually:

```text
Client
  |
  v
Go API Gateway
  |
  v
File Service
  |
  +-- File storage
  |
  +-- Qdrant files collection
```

The client should never directly access:

* Qdrant.
* Internal file storage.
* Internal service APIs.

The File Service remains responsible for file ownership and data management.

---

# 22. Future Memory Management

Aurora will eventually provide a client-facing interface for browsing and managing memories.

The user should eventually be able to:

* Browse memories.
* Search memories.
* View individual memories.
* Edit memories.
* Delete memories.
* Correct inaccurate memories.
* View memory metadata.
* Potentially view the origin of a memory.
* Potentially manually create a memory.

Conceptually:

```text
Client
  |
  v
Go API Gateway
  |
  v
Memory Service
  |
  v
Qdrant memories collection
```

The client should never directly access the Qdrant memory collection.

The Memory Service remains responsible for memory storage and management.

---

# 23. Future Management APIs

Possible file operations:

```text
GET    /api/v1/files
GET    /api/v1/files/{id}
POST   /api/v1/files
PATCH  /api/v1/files/{id}
DELETE /api/v1/files/{id}
GET    /api/v1/files/{id}/chunks
```

Possible memory operations:

```text
GET    /api/v1/memories
GET    /api/v1/memories/{id}
PATCH  /api/v1/memories/{id}
DELETE /api/v1/memories/{id}
```

These are examples and are not finalized APIs.

The API should be designed around actual requirements and existing implementation details.

---

# 24. Resource Ownership

The following ownership model should be maintained.

| Component            | Owns                                                                        |
| -------------------- | --------------------------------------------------------------------------- |
| Go API Gateway       | External API boundary, authentication, routing, gateway-level authorization |
| Conversation Service | Conversations, messages, conversation state                                 |
| File Service         | Files, file metadata, file processing, file chunks                          |
| Memory Service       | Long-term memories and memory metadata                                      |
| LLM Gateway          | LLM provider integrations                                                   |
| STT Gateway          | STT provider integrations                                                   |
| TTS Gateway          | TTS provider integrations                                                   |
| Qdrant               | Vector storage used by the owning services                                  |

The table describes intended ownership, not necessarily the current implementation.

---

# 25. Gateway and Provider Boundaries

Higher-level services should depend on stable interfaces rather than concrete providers.

Conceptually:

```text
                     Aurora
                        |
       +----------------+----------------+
       |                |                |
       v                v                v
 LLM Gateway       STT Gateway       TTS Gateway
       |                |                |
       v                v                v
LLM providers       STT providers    TTS providers
```

Current providers:

```text
LLM Gateway
 |
 +-- Ollama
 +-- future: vLLM
 +-- future: llama.cpp
 +-- future: LM Studio

STT Gateway
 |
 +-- Whisper
 +-- future STT providers

TTS Gateway
 |
 +-- Kokoro
 +-- future TTS providers
```

The gateways should isolate:

* Provider configuration.
* Model configuration.
* Provider selection.
* Request/response adaptation.
* Streaming.
* Provider-specific behavior.
* Error handling.
* Connection management where applicable.

The Conversation Service should not import provider-specific libraries directly.

---

# 26. Load Balancing

The Go API Gateway may also provide load balancing when Aurora has multiple instances of a service.

Initially, Aurora may run with a single instance:

```text
Go API Gateway
      |
      +----> Conversation Service
      |
      +----> Memory Service
      |
      +----> File Service
```

Later:

```text
                         Go API Gateway
                                |
                 +--------------+--------------+
                 |              |              |
                 v              v              v
          Conversation     Conversation   Conversation
           Service #1       Service #2     Service #3
```

The gateway can distribute requests across instances.

Do not introduce unnecessary load-balancing complexity while Aurora is still a simple single-instance application.

The architecture should support scaling without requiring it prematurely.

---

# 27. Microservice Migration Strategy

Aurora should NOT be blindly split into many microservices.

The initial architectural candidates are:

1. Go API Gateway.
2. Conversation Service.
3. LLM Gateway.
4. File/Document Service.
5. Memory Service.
6. STT Gateway.
7. TTS Gateway.

These are architectural targets, not necessarily existing independent services.

Before extracting a service, use Graphify to analyze the actual codebase.

For every proposed boundary, inspect:

* Dependencies.
* Reverse dependencies.
* Shared state.
* Shared database access.
* Circular dependencies.
* Coupling.
* Package relationships.
* Data ownership.
* Required interfaces.
* Runtime communication.
* Configuration dependencies.
* Testing dependencies.

Do not assume that directory boundaries are service boundaries.

Do not create a service simply because the architecture diagram contains a box for it.

A component should become an independent service only when there is a concrete benefit.

---

# 28. Graphify Requirement

Graphify is available in the project and should be used when analyzing the architecture.

Before proposing a major refactoring:

1. Inspect the Graphify graph.
2. Identify highly coupled components.
3. Identify dependency clusters.
4. Identify candidate bounded contexts.
5. Identify cross-boundary dependencies.
6. Identify shared state.
7. Identify shared storage access.
8. Compare the findings with the proposed architecture.
9. Determine whether the proposed service boundary is actually supported by the existing code.

Do not modify the code merely because a theoretical architecture suggests a change.

The existing implementation is the source of truth.

---

# 29. Development Workflow

The development process should be incremental and evidence-driven.

## Phase 1 — Understand

Before changing code:

1. Inspect the repository structure.
2. Inspect the existing implementation.
3. Use Graphify to understand dependencies.
4. Identify application entry points.
5. Identify existing services, modules, and packages.
6. Identify database access.
7. Identify Qdrant access.
8. Identify current LLM integration.
9. Identify current STT integration.
10. Identify current TTS integration.
11. Identify file processing.
12. Identify file retrieval.
13. Identify memory extraction.
14. Identify memory retrieval.
15. Identify existing authentication.
16. Identify existing tests.

Do not make architectural changes during this phase unless explicitly requested.

---

## Phase 2 — Map Responsibilities

Create a clear map of:

* Components.
* Responsibilities.
* Dependencies.
* Data ownership.
* External providers.
* Storage access.
* Communication paths.
* Authentication flow.
* Authorization flow.

Determine which responsibilities are currently mixed together.

Do not assume the desired architecture already matches the implementation.

---

## Phase 3 — Identify Boundaries

For every potential service boundary, determine:

* What data does it own?
* What functionality does it own?
* Which components depend on it?
* Which components does it depend on?
* Does it share state with other components?
* Does it directly access storage?
* Does it depend on provider-specific libraries?
* Can it expose a stable interface?
* Would extraction actually reduce coupling?
* Would extraction introduce unnecessary distributed-system complexity?

Use Graphify to support these decisions.

---

## Phase 4 — Design the API Gateway

Before implementing the Go API Gateway:

1. Identify current application entry points.
2. Identify existing authentication mechanisms.
3. Define JWT validation requirements.
4. Identify public operations.
5. Identify internal operations.
6. Define routing boundaries.
7. Determine how authenticated user identity is propagated.
8. Determine gateway-level authorization.
9. Determine service-level authorization.
10. Determine which services should remain internal.
11. Design the API so future file and memory management can be added cleanly.

The gateway should remain thin.

---

## Phase 5 — Propose the Architecture

Before implementation, produce an architecture proposal containing:

* Service boundaries.
* Responsibilities.
* Data ownership.
* APIs and interfaces.
* Authentication flow.
* Authorization flow.
* Communication patterns.
* Dependency relationships.
* Extraction order.
* Migration strategy.
* Risks.
* Expected benefits.

Do not immediately implement the entire architecture.

The architecture should be reviewed before significant changes are made.

---

# 30. Incremental Refactoring

Once the architecture is agreed upon:

1. Extract one responsibility at a time.
2. Preserve existing behavior.
3. Keep interfaces small.
4. Avoid unnecessary abstractions.
5. Keep provider-specific logic isolated.
6. Maintain backwards compatibility where practical.
7. Add or update tests around changed behavior.
8. Verify the dependency graph after major changes.
9. Verify authentication and authorization boundaries.
10. Verify data ownership.

Do not attempt to convert the entire monolith into independent services in one operation.

---

# 31. Verification

After each significant refactoring:

* Run existing tests.
* Add tests for new behavior.
* Verify service interfaces.
* Verify data ownership.
* Verify Qdrant access boundaries.
* Verify provider isolation.
* Verify JWT validation.
* Verify authenticated user propagation.
* Verify resource ownership checks.
* Verify API Gateway routing.
* Inspect Graphify again when dependency structure changes significantly.
* Check for newly introduced circular dependencies.
* Check that existing behavior has not unintentionally changed.

---

# 32. Development Rules

Before making architectural changes:

* Understand the existing implementation.
* Treat the existing code as the source of truth.
* Use Graphify when dependency analysis is useful.
* Do not assume planned features already exist.
* Do not implement future capabilities unless explicitly requested.
* Prefer incremental refactoring.
* Preserve existing behavior.
* Add or update tests around changed behavior.
* Avoid unnecessary abstractions.
* Avoid creating microservices simply for the sake of having microservices.
* Keep service ownership clear.
* Keep Qdrant access behind the appropriate service.
* Keep provider-specific implementations behind their gateways.
* Do not make the Conversation Service depend directly on Whisper.
* Do not make the Conversation Service depend directly on Kokoro.
* Do not make the Conversation Service depend directly on a specific LLM provider.
* Do not allow external clients to access Qdrant directly.
* Do not allow external clients to bypass the Go API Gateway.
* Validate JWTs at the API Gateway.
* Do not trust client-supplied user IDs as authenticated identity.
* Keep domain-level resource authorization inside the owning service.
* Keep the Go API Gateway focused on API-level concerns.
* Do not turn the API Gateway into a business-logic service.
* Do not introduce distributed-system complexity unless it provides a concrete benefit.
* Prefer simple internal boundaries before introducing network boundaries.
* Do not rewrite working code simply to make it match the target architecture.
* When uncertain whether something is implemented, inspect the code instead of assuming it exists.

---

# 33. Future Perception

Aurora may eventually have a broader perception system.

Possible future capabilities include:

* Always-on microphone.
* Voice interaction.
* Camera input.
* Visual perception.
* OCR from live visual input.
* Activity/context tracking.
* Other sensor inputs.

These capabilities should NOT be implemented as part of the current refactoring unless explicitly requested.

A future Perception Service may be introduced to manage sensor input and events.

The Perception Service should integrate with existing gateways and services rather than bypassing the architecture.

---

# 34. Current Objective

The immediate objective is to understand the existing Aurora monolith and determine a safe path toward separating responsibilities.

The first task is:

**Architectural analysis, not implementation.**

Use the actual source code and Graphify to determine how Aurora currently works.

The analysis should identify:

* Current architecture.
* Actual dependency structure.
* Application entry points.
* Current authentication.
* Current JWT-related implementation, if any.
* Major components.
* Current responsibilities.
* Data ownership.
* Qdrant access.
* LLM integration.
* STT integration.
* TTS integration.
* File processing.
* File retrieval.
* Memory extraction.
* Memory retrieval.
* Candidate service boundaries.
* API Gateway boundary.
* Required APIs and interfaces.
* Authentication flow.
* Authorization flow.
* Communication patterns.
* Extraction order.
* Risks.
* Coupling problems.
* Parts that should remain together.
* Parts that should not be extracted yet.

Only implement changes after the architecture has been analyzed and the proposed changes have been reviewed.

The goal is not to force Aurora into a predefined microservice architecture.

The goal is to understand the existing system first and evolve it toward:

* Clear ownership.
* Replaceable providers.
* Secure external access.
* JWT-based authentication.
* Clean service boundaries.
* Maintainable APIs.
* Future file management.
* Future memory management.
* Scalable components when needed.
* Minimal unnecessary complexity.
  ::

