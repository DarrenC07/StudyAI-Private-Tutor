# StudyAI roadmap

StudyAI is my personal learning project. I use it to practise building AI
features end to end: LLM chat, document parsing, retrieval (RAG) and
evaluation. Each item below is something I want to learn, with a way to
measure whether it worked. I edit the goals and the Next/Later split; threads
may tick checkboxes.

## Learning goals
- **LLM features:** prompting for grounded answers, structured (JSON) output,
  fallback across models, cost control.
- **Document parsing:** PDF, slides and Word files, including broken text
  layers and scanned pages.
- **Retrieval:** full-text search today; semantic and graph-based retrieval
  next, compared on the same questions.
- **Evals:** fixed benchmarks I can rerun after every prompt, model or
  retrieval change.

## Next
- [ ] Build `evals/` with a fixed question set from material I'm allowed to
  publish (my own or openly licensed notes), so results are reproducible
- [ ] Benchmark several models on it and switch away from the free Gemini tier
- [ ] Semantic search (pgvector) next to full-text search; compare answer
  accuracy and citation accuracy on the benchmark
- [ ] Continuous integration (CI) running the tests on SQLite and Postgres
- [ ] Screenshots for the README from a sample course

## Later
- Prerequisite links between concepts, to find the root cause of repeated
  mistakes (concept names per question exist; links don't yet)
- Experiment: vector retrieval vs concept-graph retrieval (GraphRAG)
- Parsing: images uploaded as course material; handwritten or whiteboard notes
- Test teaching approaches (worked example, analogy, diagram, guiding
  questions) and favour what is actually remembered, measured with delayed
  retests
- AI-generated practice diagrams in the style of the course slides (e.g. a new
  B+ tree to insert into), drawn as diagrams rather than images
- A small hosted demo with a sample course

## Not planned
Audio overviews, instructor or university features, course packs, ads,
pricing.
