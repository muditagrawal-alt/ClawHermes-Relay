#!/usr/bin/env python3
"""Inspect recent traces and spans stored in Arize Phoenix via GraphQL."""
from __future__ import annotations

import os
import sys
from collections import defaultdict

import httpx
from dotenv import load_dotenv


def main() -> int:
    load_dotenv()
    port = os.getenv("PHOENIX_PORT", "6006")
    project_name = os.getenv("PHOENIX_PROJECT_NAME", "claw-hermes-relay")
    url = f"http://127.0.0.1:{port}/graphql"

    query = """
    query {
      projects(first: 20) {
        edges {
          node {
            name
            traceCount
            spans(first: 50) {
              edges {
                node {
                  name
                  spanKind
                  statusCode
                  latencyMs
                  modelName
                  tokenCountTotal
                  trace {
                    traceId
                  }
                }
              }
            }
          }
        }
      }
    }
    """
    with httpx.Client(timeout=10.0, trust_env=False) as client:
        resp = client.post(url, json={"query": query})
    resp.raise_for_status()
    payload = resp.json()
    if payload.get("errors"):
        print("GraphQL errors:", payload["errors"])
        return 1

    edges = (payload.get("data") or {}).get("projects", {}).get("edges", [])
    for edge in edges:
        node = edge["node"]
        if node["name"] != project_name:
            continue
        print(f"Project: {node['name']} (traceCount={node['traceCount']})")
        by_trace: dict[str, list[dict]] = defaultdict(list)
        for s_edge in (node.get("spans") or {}).get("edges", []):
            sp = s_edge["node"]
            tid = (sp.get("trace") or {}).get("traceId") or "unknown"
            by_trace[tid].append(sp)
        for tid, spans in by_trace.items():
            print(f"  Trace {tid} ({len(spans)} spans):")
            for sp in reversed(spans):
                tok = f" tokens={sp['tokenCountTotal']}" if sp.get("tokenCountTotal") else ""
                mod = f" model={sp['modelName']}" if sp.get("modelName") else ""
                lat = f" {sp['latencyMs']:.1f}ms" if sp.get("latencyMs") is not None else ""
                print(f"    - {sp['name']} [{sp['spanKind']}] status={sp['statusCode']}{lat}{mod}{tok}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
