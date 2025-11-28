#!/usr/bin/env python3
"""
graph_matching_detector.py

Usage:
    python graph_matching_detector.py --capec capec_graphs --users user_graphs --json capec_candidates_rich.json

What it does:
- Parses GML (CAPEC) and GraphML (user) graphs using networkx.
- Implements a VF2-like backtracking matcher (custom) using a node-similarity heuristic.
- Implements an approximate GED using greedy assignment and edge edit counting.
- Produces top-3 CAPEC candidates per user graph and an HTML report with images and scores.
"""

import os
import json
import argparse
import math
import random
import re
from collections import defaultdict, Counter
from copy import deepcopy

import networkx as nx
import matplotlib.pyplot as plt

# ---------- Utilities ----------

def read_capec_gml(path):
    """Read a GML file into a networkx.DiGraph (or Graph) and extract attributes."""
    try:
        G = nx.read_gml(path)
    except Exception as e:
        # some gml exports use 'graph' top-level; try manual parse fallback
        raise
    # ensure directed
    if not G.is_directed():
        G = G.to_directed()
    return G

def read_graphml(path):
    G = nx.read_graphml(path)
    if not G.is_directed():
        G = G.to_directed()
    return G

# tokenization for label similarity
_token_split_re = re.compile(r"[^\w]+")

def tokenize_label(lbl):
    if lbl is None:
        return []
    if isinstance(lbl, (list, tuple)):
        return [str(x).lower() for x in lbl]
    s = str(lbl).lower()
    tokens = [t for t in _token_split_re.split(s) if t]
    return tokens

def jaccard(a, b):
    if not a and not b:
        return 1.0
    if not a or not b:
        return 0.0
    sa, sb = set(a), set(b)
    inter = sa & sb
    union = sa | sb
    return len(inter) / len(union)

def degree_similarity(u_deg, v_deg):
    # simple similarity: 1 - normalized absolute diff
    if u_deg == v_deg == 0:
        return 1.0
    maxd = max(u_deg, v_deg)
    if maxd == 0:
        return 1.0
    return 1.0 - (abs(u_deg - v_deg) / maxd)

def safe_get_label_attr(G, node):
    # try common attributes used in your example
    attrs = G.nodes[node]
    # common keys: 'label', 'orig_label', 'value', 'name'
    for k in ('label', 'orig_label', 'value', 'name', 'id'):
        if k in attrs and attrs[k] is not None:
            return attrs[k]
    # fallback to node id
    return str(node)

def node_similarity(G1, n1, G2, n2, weights=None):
    """
    node similarity [0,1] using:
      - token Jaccard of labels (weight w_label)
      - attribute/type match (if keys exist) (w_attr)
      - degree similarity (w_deg)
    Weights default to {'label':0.6, 'attr':0.1, 'deg':0.3}
    """
    if weights is None:
        weights = {'label':0.6, 'attr':0.1, 'deg':0.3}
    lbl1 = safe_get_label_attr(G1, n1)
    lbl2 = safe_get_label_attr(G2, n2)
    toks1 = tokenize_label(lbl1)
    toks2 = tokenize_label(lbl2)
    sim_label = jaccard(toks1, toks2)

    # attribute/type matching: look at keys like 'type', 'param_type'
    attrs1 = G1.nodes[n1]
    attrs2 = G2.nodes[n2]
    type_keys = ['type', 'param_type', 'action_type']
    match_attr = 0.0
    for k in type_keys:
        if k in attrs1 and k in attrs2:
            try:
                if str(attrs1[k]).lower() == str(attrs2[k]).lower():
                    match_attr = 1.0
                    break
            except:
                pass

    deg1_out = G1.out_degree(n1) if G1.is_directed() else G1.degree(n1)
    deg2_out = G2.out_degree(n2) if G2.is_directed() else G2.degree(n2)
    deg_sim = degree_similarity(deg1_out, deg2_out)

    sim = weights['label'] * sim_label + weights['attr'] * match_attr + weights['deg'] * deg_sim
    return float(sim)

# ---------- VF2-like matcher (heuristic, custom) ----------

def vf2_like_max_matching(G_small, G_large, time_limit=None):
    """
    Try to find a mapping from nodes in G_small to nodes in G_large maximizing sum(node_similarity)
    while preferring adjacency-preserving matches.
    This is a backtracking search with pruning and heuristics.
    Returns:
      best_mapping: dict small_node -> large_node
      best_score: sum of node similarity + adjacency bonus term
      details: { 'node_matches': { (small, large): similarity }, ...}
    NOTE: caller should ensure G_small has <= G_large nodes for subgraph search. If not, we
    will try symmetric approach and compute normalized score.
    """
    # nodes lists
    small_nodes = list(G_small.nodes())
    large_nodes = list(G_large.nodes())
    n_small = len(small_nodes)
    n_large = len(large_nodes)

    # precompute node similarities
    sim_table = {}
    for u in small_nodes:
        sim_table[u] = {}
        for v in large_nodes:
            sim_table[u][v] = node_similarity(G_small, u, G_large, v)

    # order small nodes by degree descending (heuristic)
    small_nodes_sorted = sorted(small_nodes, key=lambda u: G_small.degree(u), reverse=True)

    best = {'score': -1.0, 'mapping': {}}
    used_large = set()

    # adjacency bonus weight
    ADJ_BONUS = 0.25  # extra for each matched edge preserved (tunable)

    # upper bound heuristic: sum of best possible remaining node similarities
    best_per_small = {u: max(sim_table[u].values()) if sim_table[u] else 0.0 for u in small_nodes_sorted}

    def backtrack(i, mapping, mapped_large, current_score):
        # i: index in small_nodes_sorted
        # mapping: current small->large
        # mapped_large: set of large nodes used
        # current_score: current running score (including adjacency bonuses)
        # pruning: compute optimistic bound
        if i >= n_small:
            if current_score > best['score']:
                best['score'] = current_score
                best['mapping'] = mapping.copy()
            return

        # optimistic remaining
        optimistic = current_score + sum(best_per_small[small_nodes_sorted[j]] for j in range(i, n_small))
        if optimistic <= best['score']:
            return

        u = small_nodes_sorted[i]
        # try candidate v's sorted by sim desc
        candidates = sorted(sim_table[u].items(), key=lambda x: x[1], reverse=True)
        for v, sim_uv in candidates:
            if v in mapped_large:
                continue
            # quick skip if sim is very low
            if sim_uv < 0.05:
                # still allow a few low-sim if needed; but break after some threshold to prune
                continue
            # compute adjacency bonus if mapping preserves edges
            adj_bonus = 0.0
            # for all neighbors of u that are already mapped, check if there is corresponding edge
            for nbr in G_small.predecessors(u) if G_small.is_directed() else G_small.neighbors(u):
                if nbr in mapping:
                    mapped_v = mapping[nbr]
                    if G_large.has_edge(mapped_v, v):
                        adj_bonus += ADJ_BONUS
            for nbr in G_small.successors(u) if G_small.is_directed() else []:
                if nbr in mapping:
                    mapped_v = mapping[nbr]
                    if G_large.has_edge(v, mapped_v):
                        adj_bonus += ADJ_BONUS

            mapping[u] = v
            mapped_large.add(v)
            backtrack(i + 1, mapping, mapped_large, current_score + sim_uv + adj_bonus)
            mapped_large.remove(v)
            del mapping[u]

        # also allow possibility of leaving u unmapped (counts as 0)
        # But only if we expect possible better score later
        # Here we allow skipping at cost 0 if necessary
        backtrack(i + 1, mapping, mapped_large, current_score)

    backtrack(0, {}, set(), 0.0)
    # Normalize VF2 score to [0,1] by dividing by number of nodes in small graph
    if n_small > 0:
        normalized = best['score'] / n_small
    else:
        normalized = 0.0
    return best['mapping'], max(0.0, min(1.0, normalized)), best

# ---------- GED approximation ----------

def greedy_assignment_by_similarity(G1, G2):
    """
    Greedy one-to-one assignment of nodes in G1 to nodes in G2
    Minimizes substitution cost = 1 - node_similarity.
    Returns mapping G1_node -> G2_node and lists of unmapped nodes.
    """
    nodes1 = list(G1.nodes())
    nodes2 = list(G2.nodes())
    sim_tab = {}
    for u in nodes1:
        sim_tab[u] = {}
        for v in nodes2:
            sim_tab[u][v] = node_similarity(G1, u, G2, v)
    # build list of (cost, u, v)
    pairs = []
    for u in nodes1:
        for v in nodes2:
            cost = 1.0 - sim_tab[u][v]
            pairs.append((cost, u, v))
    pairs.sort(key=lambda x: x[0])  # smallest cost first
    mapping = {}
    used_u = set()
    used_v = set()
    for cost, u, v in pairs:
        if u in used_u or v in used_v:
            continue
        # only accept reasonable costs (allow up to cost<=1.0)
        mapping[u] = v
        used_u.add(u)
        used_v.add(v)
    unmapped_u = [u for u in nodes1 if u not in used_u]
    unmapped_v = [v for v in nodes2 if v not in used_v]
    return mapping, unmapped_u, unmapped_v

def compute_ged_approx(G1, G2):
    """
    Approximate GED:
      - node substitution cost = 1 - node_similarity (for mapped nodes)
      - node deletion cost = 1 (for unmapped nodes in G1)
      - node insertion cost = 1 (for unmapped nodes in G2)
      - edge deletion/insertion cost = 1 per missing/extra edge after node mapping
    Returns normalized GED in [0,1] (0 = identical), and GED similarity = 1 - normalized_GED
    """
    mapping, unmapped_u, unmapped_v = greedy_assignment_by_similarity(G1, G2)
    # node substitution cost
    subs_cost = 0.0
    for u, v in mapping.items():
        sim_uv = node_similarity(G1, u, G2, v)
        subs_cost += (1.0 - sim_uv)
    del_cost = len(unmapped_u) * 1.0
    ins_cost = len(unmapped_v) * 1.0

    # compute edge edit costs
    # transform edges in G1 under mapping -> expected edges in G2
    edge_del = 0
    edge_ins = 0
    # For each edge (u1->u2) in G1:
    for (u1, u2) in G1.edges():
        if u1 in mapping and u2 in mapping:
            v1 = mapping[u1]; v2 = mapping[u2]
            if not G2.has_edge(v1, v2):
                edge_del += 1
        else:
            # mapped partially or unmapped => deletion
            edge_del += 1

    # For each edge (v1->v2) in G2: if preimage edge not in G1 -> insertion
    mapped_pairs_rev = {v: u for u, v in mapping.items()}
    for (v1, v2) in G2.edges():
        if v1 in mapped_pairs_rev and v2 in mapped_pairs_rev:
            u1 = mapped_pairs_rev[v1]; u2 = mapped_pairs_rev[v2]
            if not G1.has_edge(u1, u2):
                edge_ins += 1
        else:
            edge_ins += 1

    edge_cost = edge_del + edge_ins

    total_cost = subs_cost + del_cost + ins_cost + edge_cost

    # normalize: define upper bound = max possible edits = max_nodes + max_edges * 2 approx
    max_nodes = max(G1.number_of_nodes(), G2.number_of_nodes())
    max_edges = max(G1.number_of_edges(), G2.number_of_edges())
    # safe normalizer (avoid divide by zero)
    normalizer = max(1.0, max_nodes + 2.0 * max_edges)
    normalized_ged = min(1.0, total_cost / normalizer)
    ged_sim = 1.0 - normalized_ged
    return normalized_ged, ged_sim, {
        'subs_cost': subs_cost, 'del_cost': del_cost, 'ins_cost': ins_cost,
        'edge_del': edge_del, 'edge_ins': edge_ins, 'total_cost': total_cost,
        'normalizer': normalizer
    }

# ---------- Final combined scoring & baseline ----------

def combined_score(vf2_sim, ged_sim, alpha=0.6):
    beta = 1.0 - alpha
    final = alpha * vf2_sim + beta * ged_sim
    return float(final)

def compute_baseline_similarity(userG, capec_graphs, trials=30):
    """
    Compute a baseline expected similarity by comparing `userG` to `trials` random CAPEC graphs
    (or up to available) and returning mean and std of final similarity.
    """
    sampled = random.sample(capec_graphs, min(trials, len(capec_graphs)))
    sims = []
    for _, Gcap, _ in sampled:
        map_, vf2_sim, _ = vf2_like_max_matching(userG, Gcap)
        _, ged_sim, _ = compute_ged_approx(userG, Gcap)
        sims.append(combined_score(vf2_sim, ged_sim))
    if not sims:
        return 0.0, 0.0
    mean = sum(sims) / len(sims)
    var = sum((x - mean)**2 for x in sims) / len(sims)
    std = math.sqrt(var)
    return mean, std

# ---------- Visualization / report ----------

def draw_graph(G, path_png, title=None, node_label_attr=None):
    plt.figure(figsize=(6,6))
    pos = None
    try:
        pos = nx.spring_layout(G, seed=42)
    except:
        pos = nx.random_layout(G)
    labels = {}
    for n in G.nodes():
        lbl = safe_get_label_attr(G, n) if node_label_attr is None else (G.nodes[n].get(node_label_attr, safe_get_label_attr(G,n)))
        labels[n] = (str(lbl)[:18] + '..') if len(str(lbl))>20 else str(lbl)
    nx.draw_networkx_nodes(G, pos, node_size=300)
    nx.draw_networkx_edges(G, pos, arrows=True, arrowstyle='->', arrowsize=10)
    nx.draw_networkx_labels(G, pos, labels, font_size=7)
    plt.title(title or "")
    plt.axis('off')
    plt.tight_layout()
    plt.savefig(path_png, dpi=150)
    plt.close()

def make_html_report(user_graph_path, capec_path, capec_meta, vf2_score, ged_score, final_score, out_prefix):
    user_png = out_prefix + "_user.png"
    capec_png = out_prefix + "_capec.png"
    # draw graphs
    try:
        Gu = read_graphml(user_graph_path)
    except Exception:
        Gu = None
    try:
        Gc = read_capec_gml(capec_path)
    except Exception:
        Gc = None
    if Gu is not None:
        draw_graph(Gu, user_png, title="User graph")
    if Gc is not None:
        draw_graph(Gc, capec_png, title=f"CAPEC {capec_meta.get('capec_id','?')}")

    html_path = out_prefix + ".html"
    with open(html_path, 'w', encoding='utf-8') as f:
        f.write("<html><head><meta charset='utf-8'><title>Match report</title></head><body>\n")
        f.write(f"<h2>Candidate: {capec_meta.get('name','?')} (CAPEC {capec_meta.get('capec_id','?')})</h2>\n")
        f.write("<h3>Scores</h3>\n")
        f.write(f"<p>VF2 score: {vf2_score:.4f} &nbsp;&nbsp; GED similarity: {ged_score:.4f} &nbsp;&nbsp; Final: {final_score:.4f}</p>\n")
        f.write("<h3>CAPEC summary</h3>\n")
        for k in ['capec_id','name','description','severity','likelihood','related_attack_patterns','consequences','mitigations','related_weaknesses']:
            val = capec_meta.get(k, '')
            f.write(f"<b>{k}:</b> {json.dumps(val, ensure_ascii=False)}<br/>\n")
        f.write("<h3>View graphs</h3>\n")
        if os.path.exists(user_png):
            f.write(f"<div><h4>User graph</h4><img src='{os.path.basename(user_png)}'/></div>\n")
        if os.path.exists(capec_png):
            f.write(f"<div><h4>Matched CAPEC graph</h4><img src='{os.path.basename(capec_png)}'/></div>\n")
        f.write("<p>Original files:</p>\n")
        f.write(f"<p>User graph file: {os.path.basename(user_graph_path)}</p>\n")
        f.write(f"<p>CAPEC graph file: {os.path.basename(capec_path)}</p>\n")
        f.write("</body></html>\n")
    return html_path, user_png, capec_png

# ---------- Main processing ----------

def load_all_capec_graphs(capec_dir):
    capec_graphs = []  # list of tuples (capec_id, graph, file_path)
    for fname in os.listdir(capec_dir):
        if fname.lower().endswith('.gml'):
            p = os.path.join(capec_dir, fname)
            try:
                G = read_capec_gml(p)
                # attempt to extract capec_id attr from graph or filename
                capec_id = None
                if hasattr(G, 'graph') and 'capec_id' in G.graph:
                    capec_id = G.graph.get('capec_id')
                if not capec_id:
                    # try filename like CAPEC_1.gml
                    m = re.search(r'(\d+)', fname)
                    capec_id = m.group(1) if m else fname
                capec_graphs.append((capec_id, G, p))
            except Exception as e:
                print(f"Warning: could not read {p}: {e}")
    return capec_graphs

def load_user_graphs(user_dir):
    user_graphs = []  # list of tuples (fname, graph, path)
    for fname in os.listdir(user_dir):
        if fname.lower().endswith('.graphml'):
            p = os.path.join(user_dir, fname)
            try:
                G = read_graphml(p)
                user_graphs.append((fname, G, p))
            except Exception as e:
                print(f"Warning: could not read {p}: {e}")
    return user_graphs

def lookup_capec_meta(capec_json_path):
    try:
        with open(capec_json_path, 'r', encoding='utf-8') as f:
            data = json.load(f)
        # build dict by capec_id (string)
        d = {}
        for entry in data:
            cid = str(entry.get('capec_id'))
            d[cid] = entry
        return d
    except Exception as e:
        print(f"Warning: could not load {capec_json_path}: {e}")
        return {}

def analyze_and_rank(user_graph_tuple, capec_graphs, capec_meta_dict, alpha=0.6, baseline_trials=20, top_k=3):
    fname, userG, user_path = user_graph_tuple
    results = []
    # compute baseline
    baseline_mean, baseline_std = compute_baseline_similarity(userG, capec_graphs, trials=baseline_trials)

    for capec_id, Gcap, capec_path in capec_graphs:
        # ensure smaller graph is first for VF2
        if userG.number_of_nodes() <= Gcap.number_of_nodes():
            mapping, vf2_sim, _ = vf2_like_max_matching(userG, Gcap)
        else:
            # reverse: we still compute similarity but normalize differently
            mapping, vf2_sim, _ = vf2_like_max_matching(Gcap, userG)
            # because we matched capec->user, keep vf2_sim as-is (it's normalized over smaller graph)
        normalized_ged, ged_sim, ged_info = compute_ged_approx(userG, Gcap)
        final = combined_score(vf2_sim, ged_sim, alpha=alpha)
        results.append({
            'capec_id': str(capec_id),
            'capec_path': capec_path,
            'vf2': float(vf2_sim),
            'ged_sim': float(ged_sim),
            'final': float(final),
            'ged_info': ged_info
        })
    # sort descending by final
    results_sorted = sorted(results, key=lambda x: x['final'], reverse=True)
    top = results_sorted[:top_k]
    # enrich with metadata
    enriched = []
    for r in top:
        meta = capec_meta_dict.get(r['capec_id'], {})
        enriched.append({
            'capec_id': r['capec_id'],
            'name': meta.get('name', ''),
            'description': meta.get('description', ''),
            'severity': meta.get('severity', ''),
            'likelihood': meta.get('likelihood', ''),
            'related_attack_patterns': meta.get('related_attack_patterns', []),
            'consequences': meta.get('consequences', []),
            'mitigations': meta.get('mitigations', []),
            'related_weaknesses': meta.get('related_weaknesses', []),
            'vf2': r['vf2'],
            'ged_sim': r['ged_sim'],
            'final': r['final'],
            'capec_path': r['capec_path']
        })
    # determine suspiciousness against baseline (z-score)
    suspicious_flags = []
    for r in enriched:
        z = (r['final'] - baseline_mean) / (baseline_std + 1e-9)
        r['baseline_mean'] = baseline_mean
        r['baseline_std'] = baseline_std
        r['z_score_vs_baseline'] = z
        r['suspicious'] = True if z > 2.0 else False
        suspicious_flags.append(r['suspicious'])
    return enriched

def main(capec_dir, user_dir, capec_json_path, out_dir='out_reports', alpha=0.6):
    os.makedirs(out_dir, exist_ok=True)
    capec_graphs = load_all_capec_graphs(capec_dir)
    user_graphs = load_user_graphs(user_dir)
    capec_meta = lookup_capec_meta(capec_json_path)

    overall_results = {}
    for ug in user_graphs:
        top_matches = analyze_and_rank(ug, capec_graphs, capec_meta, alpha=alpha)
        overall_results[ug[0]] = top_matches
        # build individual report for top1 (and small summary for top3)
        for i, cand in enumerate(top_matches):
            out_prefix = os.path.join(out_dir, f"report_{ug[0]}_top{i+1}")
            html_path, user_png, capec_png = make_html_report(ug[2], cand['capec_path'], cand, cand['vf2'], cand['ged_sim'], cand['final'], out_prefix)
            print(f"Report written: {html_path}")

    # write JSON
    json_out = os.path.join(out_dir, 'results_top3.json')
    with open(json_out, 'w', encoding='utf-8') as f:
        json.dump(overall_results, f, indent=2, ensure_ascii=False)
    print("All done. Results written to", json_out)

if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument('--capec', required=True, help='Path to capec_graphs folder (GML files)')
    parser.add_argument('--users', required=True, help='Path to user_graphs folder (GraphML files)')
    parser.add_argument('--json', required=True, help='capec_candidates_rich.json path')
    parser.add_argument('--out', default='out_reports', help='output folder')
    parser.add_argument('--alpha', type=float, default=0.6, help='weight for VF2 in final score (0..1)')
    args = parser.parse_args()
    main(args.capec, args.users, args.json, out_dir=args.out, alpha=args.alpha)
