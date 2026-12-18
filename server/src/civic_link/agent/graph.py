"""Read-only graph tools for the local chat."""
from __future__ import annotations

from collections import defaultdict
from pathlib import Path
import re
import unicodedata

import networkx as nx

from ..common import ROOT
from ..graph.build import RELATIONS, load_snapshot
from .graph_access import GraphAccessMixin


def _name(value: str) -> str:
    """Normalize only Unicode, case, and whitespace; do not guess entities."""
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", value)).casefold()


class GraphTool(GraphAccessMixin):
    """A bounded one-hop lookup with explicit target-resolution outcomes.

    ``direction`` and limits belong to application configuration, not LLM args.
    Defaults are implementation starting points, not performance-selected values.
    """

    name = "graph"
    supported_relations = tuple(RELATIONS)

    def __init__(self, graph, evidence, chunks, documents, *,
                 max_relations: int = 20, max_evidence: int = 50,
                 direction: str = "outgoing", max_body_chars: int = 12000):
        if not isinstance(graph, nx.MultiDiGraph):
            raise ValueError("GraphTool requires a directed multigraph")
        if direction not in {"outgoing", "incoming", "both"}:
            raise ValueError("direction must be outgoing, incoming, or both")
        if any(type(n) is not int or n < 1 for n in (max_relations, max_evidence)):
            raise ValueError("Graph result limits must be positive integers")
        self.graph = graph
        self.evidence = evidence
        self.chunks = chunks
        self.documents = documents
        self.max_relations = max_relations
        self.max_evidence = max_evidence
        self.direction = direction
        names = defaultdict(set)
        law_names = defaultdict(set)
        for _, node in graph.nodes(data=True):
            if node.get("type") == "Law":
                law_names[node.get("source_document_id")].add(node["label"])
        for node_id, node in graph.nodes(data=True):
            aliases = [node.get("label", ""), *node.get("aliases", [])]
            if node.get("type") == "Article":
                locator = node.get("locator", "")
                aliases.append(locator)
                # These names use existing document/locator properties; they do
                # not create a new graph relationship or infer a legal citation.
                for law_name in law_names[node.get("source_document_id")]:
                    aliases.extend((f"{law_name} {locator}",
                                    f"{law_name} {node.get('label', '')}"))
            for alias in aliases:
                if isinstance(alias, str) and len(key := _name(alias)) >= 3:
                    names[key].add(node_id)
        # Keep exactly the unambiguous aliases eligible for question matching.
        # Bucket by the first three characters instead of scanning every law
        # and article title for each short question.
        self._prefixes = defaultdict(list)
        for alias, matches in names.items():
            if len(matches) == 1 and not re.fullmatch(r'제\d+조.*', alias):
                self._prefixes[alias[:3]].append((alias, next(iter(matches))))
        self._init_access(max_body_chars)

    def explicit_nodes(self, question):
        normalized = _name(question)
        return {node for i in range(len(normalized) - 2)
                for alias, node in self._prefixes.get(normalized[i:i + 3], ())
                if normalized.startswith(alias, i)}

    @classmethod
    def from_files(cls, db=ROOT / "data/corpus/civic.sqlite",
                   graph_path=ROOT / "data/graph/graph.json", **options):
        """Load verified graph bindings and the matching read-only corpus."""
        return cls(*load_snapshot(Path(graph_path), Path(db)), **options)

    def _target(self, node_id):
        node = self.graph.nodes[node_id]
        return {"id": node_id, "label": node["label"], "type": node["type"]}

    def _records(self, kind, owner):
        ids = self.evidence.get(f"{kind}_bindings", {}).get(owner, [])
        return [(eid, self.evidence["records"][eid]) for eid in sorted(ids)]

    def _chunk_ids(self, records):
        ids = []
        for _, record in records:
            for cid in record["chunk_ids"]:
                chunk = self.chunks[cid]
                document = self.documents[chunk["document_id"]]
                if chunk["document_id"] != record["source_document_id"]:
                    raise ValueError("Graph evidence points to the wrong document")
                if not document.get("source_url"):
                    raise ValueError("Graph evidence has no registered source")
                if cid not in ids:
                    ids.append(cid)
        return ids

    def _edge_rows(self, target, relation):
        rows = {}
        if self.direction in {"outgoing", "both"}:
            for u, v, key, edge in self.graph.out_edges(target, keys=True, data=True):
                if edge["relation"] == relation:
                    rows[u, v, key] = (u, v, key, edge, v)
        if self.direction in {"incoming", "both"}:
            for u, v, key, edge in self.graph.in_edges(target, keys=True, data=True):
                if edge["relation"] == relation:
                    rows[u, v, key] = (u, v, key, edge, u)
        return [rows[key] for key in sorted(rows)]

    def run(self, arguments: dict) -> dict:
        return self.read(arguments)
