"""Workspace-scoped ChromaDB retrieval, NetworkX join expansion, and value linking."""

import re
from dataclasses import dataclass, field
from typing import Any

import chromadb
import networkx as nx  # type: ignore[import-untyped]
from chromadb.api import ClientAPI
from chromadb.api.models.Collection import Collection
from networkx.algorithms.approximation import steiner_tree  # type: ignore[import-untyped]

from app.core.embeddings import EmbeddingProvider, get_embedder

_WORD_RE = re.compile(r"[a-z0-9]+")


@dataclass(frozen=True)
class SchemaDoc:
    """Schema item indexed into ChromaDB `schema_items`."""

    table_name: str
    column_name: str = ""
    text: str = ""


@dataclass(frozen=True)
class ColumnValueDoc:
    """Low/high-cardinality value indexed for value linking."""

    table_name: str
    column_name: str
    value: str


@dataclass(frozen=True)
class VerifiedExampleDoc:
    """Verified NL-to-SQL example indexed into `verified_examples`."""

    example_id: str
    question: str
    sql: str
    is_benchmark: bool = False


@dataclass(frozen=True)
class JoinEdge:
    """Join edge eligible for NetworkX graph (enforced FK or approved semantic join)."""

    from_table: str
    from_column: str
    to_table: str
    to_column: str
    origin: str = "enforced"
    approved: bool = False


@dataclass(frozen=True)
class RetrievalResult:
    """Combined retrieval output for a user question."""

    seed_tables: list[str] = field(default_factory=list)
    expanded_tables: list[str] = field(default_factory=list)
    join_paths: list[str] = field(default_factory=list)
    matched_values: list[ColumnValueDoc] = field(default_factory=list)
    verified_examples: list[VerifiedExampleDoc] = field(default_factory=list)
    top_schema_score: float = 0.0
    top_example_similarity: float = 0.0


def _distance_to_cosine_similarity(distance: float) -> float:
    """Convert squared L2 distance on unit-normalized vectors into [0, 1] cosine similarity."""
    return round(max(0.0, min(1.0, 1.0 - (float(distance) / 2.0))), 4)


def compute_lexical_schema_relevance(
    question: str,
    table_names: list[str],
    column_names: list[str],
) -> float:
    """Compute real [0, 1] lexical token/trigram overlap between question and schema identifiers."""
    q_tokens = {t for t in _WORD_RE.findall(question.lower()) if len(t) >= 3}
    if not q_tokens:
        return 0.0
    schema_tokens: set[str] = set()
    for ident in [*table_names, *column_names]:
        for part in _WORD_RE.findall(ident.lower()):
            if len(part) >= 2:
                schema_tokens.add(part)
    if not schema_tokens:
        return 0.0

    matched = 0.0
    for qt in q_tokens:
        if qt in schema_tokens or qt.rstrip("s") in schema_tokens:
            matched += 1.0
        elif any(qt.startswith(st) or st.startswith(qt) for st in schema_tokens if len(st) >= 3):
            matched += 0.75
    return round(max(0.0, min(1.0, matched / max(min(len(q_tokens), 4), 1))), 4)


def _char_trigrams(text: str) -> set[str]:
    """Compute lowercase character trigrams for fuzzy value matching."""
    cleaned = f" {text.lower().strip()} "
    if len(cleaned) < 3:
        return {cleaned}
    return {cleaned[i : i + 3] for i in range(len(cleaned) - 2)}


def match_high_cardinality_values(
    question: str,
    candidates: list[ColumnValueDoc],
    threshold: float = 0.35,
    limit: int = 5,
) -> list[ColumnValueDoc]:
    """Case-insensitive exact/substring and character-trigram value matcher."""
    q_lower = question.lower()
    q_tokens = _WORD_RE.findall(q_lower)
    scored: list[tuple[float, ColumnValueDoc]] = []

    for doc in candidates:
        val_lower = doc.value.lower().strip()
        if not val_lower:
            continue
        if val_lower in q_lower:
            scored.append((1.0, doc))
            continue

        val_tris = _char_trigrams(val_lower)
        best = 0.0
        for tok in q_tokens:
            if len(tok) < 3:
                continue
            tok_tris = _char_trigrams(tok)
            union = val_tris | tok_tris
            if union:
                score = len(val_tris & tok_tris) / len(union)
                best = max(best, score)
        if best >= threshold:
            scored.append((best, doc))

    scored.sort(key=lambda item: item[0], reverse=True)
    return [item[1] for item in scored[:limit]]


def build_join_graph(edges: list[JoinEdge]) -> nx.Graph:
    """Build an undirected NetworkX graph over enforced keys and approved joins only."""
    graph = nx.Graph()
    for edge in edges:
        if edge.origin == "enforced" or edge.approved:
            graph.add_node(edge.from_table)
            graph.add_node(edge.to_table)
            graph.add_edge(
                edge.from_table,
                edge.to_table,
                weight=1.0,
                condition=f"{edge.from_table}.{edge.from_column} = {edge.to_table}.{edge.to_column}",
            )
    return graph


def expand_tables_with_steiner_tree(
    graph: nx.Graph,
    seed_tables: list[str],
) -> tuple[list[str], list[str]]:
    """Expand seed tables with intermediate bridge tables via Steiner-tree approximation."""
    ordered = list(dict.fromkeys(seed_tables))
    if len(ordered) <= 1 or graph.number_of_nodes() == 0:
        return ordered, []

    in_graph = [t for t in ordered if t in graph]
    if len(in_graph) <= 1:
        return ordered, []

    expanded_set: set[str] = set(ordered)
    join_conditions: list[str] = []

    # Run Steiner tree per connected component containing >= 2 terminal tables
    for component_nodes in nx.connected_components(graph):
        terminals = [t for t in in_graph if t in component_nodes]
        if len(terminals) < 2:
            continue
        sub = graph.subgraph(component_nodes)
        tree = steiner_tree(sub, terminals, weight="weight")
        for node in tree.nodes:
            expanded_set.add(str(node))
        for u, v, data in tree.edges(data=True):
            cond = data.get("condition")
            if isinstance(cond, str) and cond:
                join_conditions.append(cond)
            else:
                join_conditions.append(f"{u} -- {v}")

    # Preserve seed order first, then appended bridge tables sorted
    bridge = sorted(expanded_set - set(ordered))
    return ordered + bridge, sorted(set(join_conditions))


class ChromaRetriever:
    """Persistent ChromaDB retriever scoped by workspace_id and source_id."""

    def __init__(self, persist_dir: str, embedder: EmbeddingProvider) -> None:
        """Initialize PersistentClient and the three domain collections."""
        self._client: ClientAPI = chromadb.PersistentClient(path=persist_dir)
        self._embedder = embedder
        self._schema_col: Collection = self._client.get_or_create_collection("schema_items")
        self._values_col: Collection = self._client.get_or_create_collection("column_values")
        self._examples_col: Collection = self._client.get_or_create_collection("verified_examples")

    @staticmethod
    def _scope_filter(workspace_id: str, source_id: str) -> dict[str, Any]:
        """Build ChromaDB metadata filter for strict workspace/source isolation."""
        return {"$and": [{"workspace_id": workspace_id}, {"source_id": source_id}]}

    def index_schema_items(
        self,
        workspace_id: str,
        source_id: str,
        docs: list[SchemaDoc],
    ) -> None:
        """Upsert schema items for a workspace/source."""
        if not docs:
            return
        ids = [
            f"{workspace_id}:{source_id}:schema:{d.table_name}:{d.column_name or '__table__'}"
            for d in docs
        ]
        texts = [d.text or f"{d.table_name} {d.column_name}".strip() for d in docs]
        embeddings = self._embedder.embed_texts(texts)
        metadatas: list[dict[str, str | int | float | bool]] = [
            {
                "workspace_id": workspace_id,
                "source_id": source_id,
                "table_name": d.table_name,
                "column_name": d.column_name,
            }
            for d in docs
        ]
        self._schema_col.upsert(
            ids=ids,
            documents=texts,
            embeddings=embeddings,  # type: ignore[arg-type]
            metadatas=metadatas,  # type: ignore[arg-type]
        )

    def index_column_values(
        self,
        workspace_id: str,
        source_id: str,
        docs: list[ColumnValueDoc],
    ) -> None:
        """Upsert low-cardinality column values for value linking."""
        if not docs:
            return
        ids = [
            f"{workspace_id}:{source_id}:val:{d.table_name}:{d.column_name}:{d.value.lower()}"
            for d in docs
        ]
        texts = [f"{d.table_name} {d.column_name} {d.value}" for d in docs]
        embeddings = self._embedder.embed_texts(texts)
        metadatas: list[dict[str, str | int | float | bool]] = [
            {
                "workspace_id": workspace_id,
                "source_id": source_id,
                "table_name": d.table_name,
                "column_name": d.column_name,
                "value": d.value,
            }
            for d in docs
        ]
        self._values_col.upsert(
            ids=ids,
            documents=texts,
            embeddings=embeddings,  # type: ignore[arg-type]
            metadatas=metadatas,  # type: ignore[arg-type]
        )

    def index_verified_examples(
        self,
        workspace_id: str,
        source_id: str,
        docs: list[VerifiedExampleDoc],
    ) -> None:
        """Upsert verified NL-to-SQL examples (with benchmark flag for eval isolation)."""
        if not docs:
            return
        ids = [f"{workspace_id}:{source_id}:ex:{d.example_id}" for d in docs]
        texts = [d.question for d in docs]
        embeddings = self._embedder.embed_texts(texts)
        metadatas: list[dict[str, str | int | float | bool]] = [
            {
                "workspace_id": workspace_id,
                "source_id": source_id,
                "example_id": d.example_id,
                "sql": d.sql,
                "is_benchmark": d.is_benchmark,
            }
            for d in docs
        ]
        self._examples_col.upsert(
            ids=ids,
            documents=texts,
            embeddings=embeddings,  # type: ignore[arg-type]
            metadatas=metadatas,  # type: ignore[arg-type]
        )

    def retrieve(
        self,
        workspace_id: str,
        source_id: str,
        question: str,
        *,
        top_k: int = 6,
        join_edges: list[JoinEdge] | None = None,
        high_cardinality_values: list[ColumnValueDoc] | None = None,
        eval_mode: bool = False,
    ) -> RetrievalResult:
        """Retrieve top-k schema items, Steiner join tables, value matches, and examples."""
        q_vec = self._embedder.embed_query(question)
        scope = self._scope_filter(workspace_id, source_id)

        seed_tables: list[str] = []
        top_schema_score = 0.0
        schema_count = self._schema_col.count()
        if schema_count > 0:
            res = self._schema_col.query(
                query_embeddings=[q_vec],  # type: ignore[arg-type]
                n_results=min(top_k, schema_count),
                where=scope,
            )
            metas = (res.get("metadatas") or [[]])[0]
            dists = (res.get("distances") or [[]])[0]
            if dists:
                top_schema_score = max(_distance_to_cosine_similarity(float(d)) for d in dists)
            for meta in metas:
                tbl = str(meta.get("table_name", ""))
                if tbl and tbl not in seed_tables:
                    seed_tables.append(tbl)

        matched_values: list[ColumnValueDoc] = []
        val_count = self._values_col.count()
        if val_count > 0:
            vres = self._values_col.query(
                query_embeddings=[q_vec],  # type: ignore[arg-type]
                n_results=min(top_k, val_count),
                where=scope,
            )
            vmetas = (vres.get("metadatas") or [[]])[0]
            for meta in vmetas:
                tbl = str(meta.get("table_name", ""))
                col = str(meta.get("column_name", ""))
                val = str(meta.get("value", ""))
                if tbl and col and val:
                    matched_values.append(
                        ColumnValueDoc(table_name=tbl, column_name=col, value=val)
                    )
                    if tbl not in seed_tables:
                        seed_tables.append(tbl)

        if high_cardinality_values:
            hc_hits = match_high_cardinality_values(question, high_cardinality_values)
            for hit in hc_hits:
                if hit not in matched_values:
                    matched_values.append(hit)
                if hit.table_name not in seed_tables:
                    seed_tables.append(hit.table_name)

        graph = build_join_graph(join_edges or [])
        expanded_tables, join_paths = expand_tables_with_steiner_tree(graph, seed_tables)

        examples: list[VerifiedExampleDoc] = []
        top_example_similarity = 0.0
        ex_count = self._examples_col.count()
        if ex_count > 0:
            ex_where: dict[str, Any] = (
                {
                    "$and": [
                        {"workspace_id": workspace_id},
                        {"source_id": source_id},
                        {"is_benchmark": False},
                    ]
                }
                if eval_mode
                else scope
            )
            eres = self._examples_col.query(
                query_embeddings=[q_vec],  # type: ignore[arg-type]
                n_results=min(3, ex_count),
                where=ex_where,
            )
            emetas = (eres.get("metadatas") or [[]])[0]
            edocs = (eres.get("documents") or [[]])[0]
            edists = (eres.get("distances") or [[]])[0]
            if edists:
                top_example_similarity = max(
                    _distance_to_cosine_similarity(float(d)) for d in edists
                )
            for meta, q_text in zip(emetas, edocs, strict=False):
                examples.append(
                    VerifiedExampleDoc(
                        example_id=str(meta.get("example_id", "")),
                        question=str(q_text),
                        sql=str(meta.get("sql", "")),
                        is_benchmark=bool(meta.get("is_benchmark", False)),
                    )
                )

        return RetrievalResult(
            seed_tables=seed_tables,
            expanded_tables=expanded_tables,
            join_paths=join_paths,
            matched_values=matched_values,
            verified_examples=examples,
            top_schema_score=top_schema_score,
            top_example_similarity=top_example_similarity,
        )


def measure_retrieval_recall(
    cases: list[tuple[str, set[str]]],
    retriever: ChromaRetriever,
    workspace_id: str,
    source_id: str,
    join_edges: list[JoinEdge],
    top_k: int = 4,
) -> tuple[float, float]:
    """Compute (mean_table_recall, full_hit_rate) across benchmark retrieval cases."""
    if not cases:
        return 0.0, 0.0
    recalls: list[float] = []
    full_hits = 0
    for question, expected in cases:
        result = retriever.retrieve(
            workspace_id,
            source_id,
            question,
            top_k=top_k,
            join_edges=join_edges,
            eval_mode=True,
        )
        retrieved = set(result.expanded_tables)
        recall = len(retrieved & expected) / len(expected) if expected else 1.0
        recalls.append(recall)
        if expected.issubset(retrieved):
            full_hits += 1
    return round(sum(recalls) / len(recalls), 4), round(full_hits / len(cases), 4)


def build_retriever(
    persist_dir: str, embedding_model: str, *, preload_embeddings: bool
) -> ChromaRetriever:
    """Build a ChromaRetriever with the embedder matching the indexing path.

    When embeddings were preloaded at startup the sentence-transformer
    embedder is used; otherwise the deterministic hash embedder is used for
    both indexing and retrieval so vectors stay comparable offline.
    """
    embedder = get_embedder(
        embedding_model, use_hash_fallback=not preload_embeddings
    )
    return ChromaRetriever(persist_dir, embedder)


def format_retrieval_context(result: RetrievalResult) -> str:
    """Render retrieval hits as prompt context (join paths, verified examples, value hints)."""
    lines: list[str] = []
    if result.join_paths:
        lines.append("Recommended join paths across related tables:")
        for jp in result.join_paths:
            lines.append(f"- {jp}")
    if result.verified_examples:
        lines.append("Verified examples (question -> SQL):")
        for ex in result.verified_examples:
            lines.append(f"- Q: {ex.question}\n  SQL: {ex.sql}")
    if result.matched_values:
        lines.append("Matched column values mentioned in the question:")
        for mv in result.matched_values:
            lines.append(f"- {mv.table_name}.{mv.column_name} = {mv.value!r}")
    return "\n".join(lines)
