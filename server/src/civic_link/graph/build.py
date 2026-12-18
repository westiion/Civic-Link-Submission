"""Validate the bundled graph and its bindings to the local SQLite snapshot."""
from collections import Counter
from contextlib import closing
import json
from pathlib import Path

import networkx as nx
from ..common import connect, digest

VERSION = 'week3-restricted-v3'
NODE_REQUIRED = {
    'Service': ['label', 'category', 'registry_sha256', 'aliases', 'entry_source_document_id'],
    'Document': ['label', 'document_kind'],
    'Agency': ['label', 'agency_scope'],
    'Article': ['label', 'source_document_id', 'locator'],
    'Law': ['label', 'source_document_id', 'effective_date'],
}
RELATIONS = {
    'REQUIRES': ('Service', 'Document'), 'HANDLED_BY': ('Service', 'Agency'),
    'GROUNDED_BY': ('Service', 'Article'), 'PART_OF': ('Article', 'Law'),
    'REFERENCES': ('Article', 'Article'),
}


def _corpus_rows(db):
    return {table: [tuple(row) for row in db.execute(f'SELECT * FROM {table} ORDER BY 1,2')]
            for table in ('services', 'documents', 'document_services', 'chunks')}


def _identity(rows):
    return digest(json.dumps(rows, ensure_ascii=False, sort_keys=True))


def corpus_identity(db):
    return _identity(_corpus_rows(db))


def _validate_record(record, docs, chunks):
    required = ('source_document_id', 'source_alias', 'chunk_ids', 'quote', 'start_char', 'end_char',
                'source_url', 'source_content_hash', 'effective_date', 'collected_at', 'last_checked_at',
                'extraction_rule', 'role', 'review_status')
    if any(key not in record for key in required) or not record['chunk_ids'] or not record['quote']:
        raise ValueError('incomplete evidence')
    start, end = record['start_char'], record['end_char']
    document_id = record['source_document_id']
    if start < 0 or end <= start:
        raise ValueError('invalid source span')
    if docs is not None:
        document = docs.get(document_id)
        if (not document or document['body'][start:end] != record['quote']
                or document['content_hash'] != record['source_content_hash']):
            raise ValueError('quote/source mismatch')
        if any(record[key] != document[key] for key in
               ('source_url', 'effective_date', 'collected_at', 'last_checked_at')):
            raise ValueError('source metadata mismatch')
    if chunks is None:
        return
    if any(key not in chunks for key in record['chunk_ids']):
        raise ValueError('unknown evidence chunk')
    covered = start
    parts = (chunks[key] for key in record['chunk_ids'])
    for chunk in sorted(parts, key=lambda row: row['start_char']):
        left, right = chunk['start_char'], chunk['end_char']
        if chunk['document_id'] != document_id or left >= end or right <= start:
            raise ValueError('wrong source chunk')
        a, b = max(start, left), min(end, right)
        if chunk['text'][a - left:b - left] != record['quote'][a - start:b - start]:
            raise ValueError('quote differs from chunk')
        if left > covered:
            raise ValueError('evidence gap')
        covered = max(covered, right)
    if covered < end:
        raise ValueError('evidence not covered')


def validate_graph(graph, evidence, docs=None, chunks=None):
    if not isinstance(graph, nx.MultiDiGraph) or graph.graph.get('schema_version') != VERSION:
        raise ValueError('unsupported graph schema')
    if (evidence.get('schema_version') != VERSION
            or evidence.get('corpus_fingerprint') != graph.graph['corpus_fingerprint']):
        raise ValueError('evidence identity mismatch')
    for node_id, node in graph.nodes(data=True):
        required = NODE_REQUIRED.get(node.get('type'))
        if not required or any(key not in node for key in required):
            raise ValueError('missing required node property')
        if any(node[key] in (None, '') for key in required if key != 'effective_date'):
            raise ValueError('null/empty required node property')
        if not evidence['node_bindings'].get(node_id):
            raise ValueError('node without evidence')

    records = evidence['records']
    edge_ids = set()
    for source, target, edge_id, edge in graph.edges(keys=True, data=True):
        left, right = graph.nodes[source], graph.nodes[target]
        if RELATIONS.get(edge.get('relation')) != (left['type'], right['type']):
            raise ValueError('disallowed relation')
        if edge_id in edge_ids:
            raise ValueError('duplicate edge ID')
        edge_ids.add(edge_id)
        bindings = evidence['edge_bindings'].get(edge_id)
        if not bindings:
            raise ValueError('edge without evidence')
        if 'qualifiers' not in edge or not edge.get('review_status'):
            raise ValueError('missing required edge property')
        source_doc = left.get('source_document_id', left.get('entry_source_document_id'))
        if any(key not in records or records[key]['source_document_id'] != source_doc for key in bindings):
            raise ValueError('edge evidence outside source')
        a, b = left.get('source_document_id'), right.get('source_document_id')
        if edge.get('document_hop') != int(bool(a and b and a != b)):
            raise ValueError('wrong document hop')
        if edge['relation'] == 'PART_OF' and a != b:
            raise ValueError('article belongs to a different law')

    for kind, owners in (('node', graph), ('edge', edge_ids)):
        for owner, ids in evidence[kind + '_bindings'].items():
            if owner not in owners or not ids or any(key not in records for key in ids):
                raise ValueError('invalid evidence binding')
    for record in records.values():
        _validate_record(record, docs, chunks)
    return dict(valid=True, nodes=len(graph), edges=graph.number_of_edges(), evidence_records=len(records),
                node_types=dict(sorted(Counter(n['type'] for _, n in graph.nodes(data=True)).items())),
                relations=dict(sorted(Counter(e['relation'] for *_, e in graph.edges(data=True)).items())))


def _read_graph(path):
    path = Path(path)
    data = json.loads(path.read_bytes())
    graph = nx.node_link_graph(data, edges='edges')
    evidence = json.loads(path.with_suffix('.evidence.json').read_bytes())
    return graph, evidence


def load_snapshot(path, db):
    """Use the very same rows for the fingerprint, span checks and later reads."""
    graph, evidence = _read_graph(path)
    with closing(connect(db)) as connection:
        connection.execute('BEGIN')
        rows = _corpus_rows(connection)
        if _identity(rows) != graph.graph['corpus_fingerprint']:
            raise ValueError('graph is stale for SQLite')

        def by_id(table, key):
            columns = [col[0] for col in connection.execute(f'SELECT * FROM {table} LIMIT 0').description]
            index = columns.index(key)
            return {row[index]: dict(zip(columns, row)) for row in rows[table]}

        chunks = by_id('chunks', 'chunk_id')
        documents = by_id('documents', 'document_id')
    validate_graph(graph, evidence, documents, chunks)
    return graph, evidence, chunks, documents


def load_graph(path, db=None):
    if db is not None:
        return load_snapshot(path, db)[:2]
    graph, evidence = _read_graph(path)
    validate_graph(graph, evidence)
    return graph, evidence
