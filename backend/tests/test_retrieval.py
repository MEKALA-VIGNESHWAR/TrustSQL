"""Tests for ChromaDB retrieval, NetworkX Steiner join expansion, value linking, and recall."""

from pathlib import Path

from app.core.embeddings import HashEmbedder
from app.core.retrieval import (
    ChromaRetriever,
    ColumnValueDoc,
    JoinEdge,
    SchemaDoc,
    VerifiedExampleDoc,
    build_join_graph,
    expand_tables_with_steiner_tree,
    match_high_cardinality_values,
    measure_retrieval_recall,
)


def _demo_shop_fixtures() -> tuple[
    list[SchemaDoc],
    list[ColumnValueDoc],
    list[VerifiedExampleDoc],
    list[JoinEdge],
]:
    """Return representative demo_shop schema docs, values, examples, and join edges."""
    schema_docs = [
        SchemaDoc("ord_hdr", "", "ord_hdr orders header order_dt status_cd net_amt total_amt"),
        SchemaDoc("ord_dtl", "", "ord_dtl order line items qty unit_price disc_amt"),
        SchemaDoc("cust_mst", "", "cust_mst customers cust_nm phone city_id segment"),
        SchemaDoc("city_mst", "", "city_mst city_nm state_nm region North South East West"),
        SchemaDoc("prod_mst", "", "prod_mst products prod_nm cat_id unit_price is_del"),
        SchemaDoc("cat_mst", "", "cat_mst categories cat_nm parent_cat_id"),
    ]
    val_docs = [
        ColumnValueDoc("city_mst", "region", "South"),
        ColumnValueDoc("city_mst", "region", "North"),
        ColumnValueDoc("city_mst", "region", "East"),
        ColumnValueDoc("city_mst", "region", "West"),
    ]
    examples = [
        VerifiedExampleDoc(
            example_id="ex1",
            question="What is total revenue in South region?",
            sql="SELECT SUM(net_amt) FROM ord_hdr ...",
            is_benchmark=False,
        ),
        VerifiedExampleDoc(
            example_id="ex_bench",
            question="Benchmark question: revenue by category last month",
            sql="SELECT cat_nm, SUM(net_amt) FROM ...",
            is_benchmark=True,
        ),
    ]
    edges = [
        JoinEdge("ord_hdr", "cust_id", "cust_mst", "cust_id", origin="enforced"),
        JoinEdge("cust_mst", "city_id", "city_mst", "city_id", origin="enforced"),
        JoinEdge("ord_dtl", "ord_id", "ord_hdr", "ord_id", origin="enforced"),
        JoinEdge("ord_dtl", "prod_id", "prod_mst", "prod_id", origin="enforced"),
        JoinEdge("prod_mst", "cat_id", "cat_mst", "cat_id", origin="enforced"),
        # Unapproved inferred edge must NOT be included in join graph
        JoinEdge("ord_hdr", "cat_id", "cat_mst", "cat_id", origin="inferred", approved=False),
    ]
    return schema_docs, val_docs, examples, edges


def test_steiner_tree_pulls_bridge_tables_and_ignores_unapproved_inferred() -> None:
    """NetworkX Steiner tree adds bridge tables and excludes unapproved inferred edges."""
    _, _, _, edges = _demo_shop_fixtures()
    graph = build_join_graph(edges)
    assert not graph.has_edge("ord_hdr", "cat_mst")

    expanded, join_paths = expand_tables_with_steiner_tree(graph, ["ord_hdr", "cat_mst"])
    assert "ord_dtl" in expanded
    assert "prod_mst" in expanded
    assert any("ord_dtl" in jp for jp in join_paths)


def test_chromadb_retrieval_scoping_value_linking_eval_exclusion_and_recall(
    tmp_path: Path,
) -> None:
    """ChromaDB retrieval scopes by workspace/source, links values, excludes bench, hits >=0.85 recall."""
    retriever = ChromaRetriever(
        persist_dir=str(tmp_path / "chroma"),
        embedder=HashEmbedder(),
    )
    schema_docs, val_docs, examples, edges = _demo_shop_fixtures()

    retriever.index_schema_items("ws-1", "src-1", schema_docs)
    retriever.index_column_values("ws-1", "src-1", val_docs)
    retriever.index_verified_examples("ws-1", "src-1", examples)

    # Index a separate workspace to confirm strict isolation
    retriever.index_schema_items(
        "ws-2",
        "src-2",
        [SchemaDoc("secret_table", "", "secret_table payroll salary")],
    )

    # Value linking: SOUTH -> South; high-cardinality trigram match for "Green Tea"
    hc_values = [
        ColumnValueDoc("prod_mst", "prod_nm", "Organic Green Tea"),
        ColumnValueDoc("prod_mst", "prod_nm", "Roasted Arabica Coffee"),
    ]
    hc_hits = match_high_cardinality_values("Show sales for greentea", hc_values, threshold=0.25)
    assert any(h.value == "Organic Green Tea" for h in hc_hits)

    res = retriever.retrieve(
        "ws-1",
        "src-1",
        "Revenue in SOUTH region",
        top_k=3,
        join_edges=edges,
        high_cardinality_values=hc_values,
        eval_mode=False,
    )
    assert "city_mst" in res.expanded_tables
    assert any(v.value == "South" for v in res.matched_values)
    assert "secret_table" not in res.expanded_tables

    # Eval mode excludes benchmark examples
    eval_res = retriever.retrieve(
        "ws-1",
        "src-1",
        "revenue by category last month",
        top_k=4,
        join_edges=edges,
        eval_mode=True,
    )
    assert all(ex.example_id != "ex_bench" for ex in eval_res.verified_examples)

    # Workspace 2 cannot see ws-1 schema items
    ws2_res = retriever.retrieve("ws-2", "src-2", "orders revenue", top_k=5)
    assert "ord_hdr" not in ws2_res.expanded_tables

    # Measure retrieval recall
    recall_cases = [
        ("Total revenue in South region", {"ord_hdr", "city_mst"}),
        ("Revenue by product category", {"ord_hdr", "cat_mst", "ord_dtl", "prod_mst"}),
        ("Customer orders and phones", {"cust_mst", "ord_hdr"}),
    ]
    mean_recall, full_hit_rate = measure_retrieval_recall(
        recall_cases, retriever, "ws-1", "src-1", edges, top_k=4
    )
    assert mean_recall >= 0.85, f"Measured recall too low: {mean_recall}"
    assert full_hit_rate >= 0.66
