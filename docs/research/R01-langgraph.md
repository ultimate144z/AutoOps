# R1 · LangGraph persistence

Reviewed 2026-12-30.

LangGraph saves a paused thread through its checkpointer and resumes using the same thread ID. An interrupted node starts again at entry. The review interrupt therefore cannot consume an approval or enqueue work before it pauses. The durable case transaction should own approval consumption and the outbox record. Typed interrupt schemas can be used once the chosen version is proven. [Interrupts and typed resume](https://docs.langchain.com/oss/python/langgraph/interrupts) · [Checkpoints](https://docs.langchain.com/oss/python/langgraph/persistence)

The spike ran with LangGraph 1.3.3, its PostgreSQL checkpointer 3.3.0, Psycopg 3.3.10, and PostgreSQL 17.12. The first process paused at `await_approval`. The second resumed the same thread at the same node with an additive state field and a typed approval input. The fixture uses a disposable native Postgres cluster. [Runnable spike](../../spikes/langgraph_resume.py) · [Pinned Python dependencies](../../spikes/requirements.lock) · [Checkpointer release](https://pypi.org/project/langgraph-checkpoint-postgres/3.3.0/)
