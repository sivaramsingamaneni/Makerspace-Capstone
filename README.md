# Makerspace V2 — Integrated Resource Planning and Operations Management System for Makerspaces

## Overview

**Makerspace-Capstone (Version 2)** is an integrated resource planning and operations management system designed for makerspaces. This repository is organized as a monorepo separating the frontend application, backend services and AI pipelines, database migrations, infrastructure configuration, documentation, and test suites.

> **Current Status:** Repository foundation initialized. Application code, database schemas, container definitions, and AI pipelines have not been implemented yet.

## Key Objectives

- Establish a clean, modular monorepo architecture separating UI, backend services, data storage, infrastructure, documentation, and testing.
- Provide operational data management backed by a relational database alongside knowledge-graph and retrieval-augmented capabilities using local AI tooling.
- Support collaborative, cross-platform development between backend/infrastructure and frontend/UI workflows.

## Planned Technology Stack

### Frontend
- **React**
- **Next.js**
- **TypeScript**

### Backend
- **Python**
- **FastAPI**

### Databases & AI
- **PostgreSQL** — operational database
- **Ollama** — locally hosted LLM inference
- **Sentence Transformers** — embedding generation
- **FAISS** — vector indexing and similarity search
- **Neo4j Community Edition** — knowledge graph
- **Cypher** — graph queries

### Infrastructure & Collaboration
- **Docker Desktop**
- **WSL2** (Windows 11)
- **GitHub**
- **Tailscale** (private connectivity between developer machines)

## High-Level Repository Structure

```text
Makerspace-Capstone/
├── frontend/                  # Next.js (React + TypeScript) web application
├── backend/                   # Python FastAPI service, RAG, and Knowledge Graph modules
│   └── app/
│       ├── api/               # API route handlers
│       ├── core/              # Core settings and shared utilities
│       ├── models/            # Persistence and domain models
│       ├── schemas/           # Request/response schemas
│       ├── services/          # Business logic services
│       ├── rag/               # Embeddings, FAISS indexing, and RAG pipeline
│       └── knowledge_graph/   # Neo4j / Cypher integration
├── database/                  # Database artifacts and migrations
│   └── migrations/            # Tracked database migration scripts
├── infrastructure/            # Containerization and local environment setup
├── docs/                      # Project documentation
│   ├── architecture/          # Architecture notes and diagrams
│   ├── requirements/          # Functional and technical requirements
│   └── api/                   # API specifications
├── tests/                     # Automated tests
│   ├── backend/               # Backend unit and service tests
│   └── integration/           # Cross-service integration tests
├── .gitignore                 # Shared exclusion rules for Python, Node, AI artifacts, and DB volumes
└── README.md                  # Root project documentation
```

## Two-Developer Responsibility Split

- **Developer 1** (*Windows 11, HP Victus*): Backend services, databases (PostgreSQL, Neo4j), local infrastructure (WSL2, Docker Desktop, Tailscale), and AI components (Ollama, Sentence Transformers, FAISS).
- **Developer 2** (*Apple Silicon MacBook Air*): Frontend application, user interface, and user experience (React, Next.js, TypeScript).

## Development Branch Workflow

The repository follows a structured branching model on GitHub:

- **`main`** — Stable, production-ready baseline branch.
- **`develop`** — Active integration branch where completed features are merged and verified.
- **Feature branches (`feature/<short-description>`)** — Created from `develop` for individual tasks or modules, and merged back into `develop` via pull requests.

## Getting Started (Cloning the Repository)

Clone the repository and switch to the `develop` branch:

```bash
git clone https://github.com/sivaramsingamaneni/Makerspace-Capstone.git
cd Makerspace-Capstone
git checkout develop
```

If creating a new feature branch:

```bash
git checkout -b feature/<topic-name>
```
