#!/usr/bin/env python3
"""
graph_matcher.py (modified runner)

- Runs the existing matching pipeline for ALL user graphs vs ALL CAPEC graphs.
- Computes dataset-level metrics if a ground_truth.json is provided.
- Does NOT change the similarity algorithm logic.
"""

import os
import math
import networkx as nx
import matplotlib.pyplot as plt
import numpy as np
from sentence_transformers import SentenceTransformer, util
import json
import re
import argparse
from collections import defaultdict

# ------------------------------ existing code (unchanged) ------------------------------
print("[INIT] Loading semantic model (MiniLM)...")
model = SentenceTransformer("all-MiniLM-L6-v2")

comparison_results = []

def normalize_label(label: str) -> str:
    l = label.lower()
    if any(x in l for x in ["fail", "unauth", "denied", "error"]):
        return "failed_access"
    if any(x in l for x in ["success", "login", "auth"]):
        return "successful_access"
    if any(x in l for x in ["protocol", "http", "udp", "https", "tcp", "net"]):
        return "network_event"
    if "firewall" in l:
        return "firewall_event"
    if any(x in l for x in ["server", "cloud", "endpoint", "application", "db"]):
        return "system_component"
    if "usb" in l:
        return "external_device"
    return l

def load_graph(path: str) -> nx.Graph:
    if path.endswith(".gml"):
        G = nx.read_gml(path)
    elif path.endswith(".graphml"):
        G = nx.read_graphml(path)
    else:
        raise ValueError(f"Unsupported graph format: {path}")
    for n, data in G.nodes(data=True):
        label = data.get("label") or data.get("orig_label") or str(n)
        data["label"] = normalize_label(label)
    return G

def visualize_match(user_graph, highlighted_nodes, file_name, score):
    # identical to your existing function
    plt.figure(figsize=(7, 6))
    subgraph = user_graph.subgraph(highlighted_nodes)
    pos = nx.spring_layout(subgraph, seed=42)
    node_colors = ["lightcoral" if n in highlighted_nodes else "lightblue" for n in subgraph.nodes()]
    nx.draw(subgraph, pos, node_color=node_colors, edge_color="gray",
            node_size=550, with_labels=False, alpha=0.85)
    labels = nx.get_node_attributes(subgraph, "label")
    nx.draw_networkx_labels(subgraph, pos, labels=labels, font_size=7)
    plt.title(f"{file_name} | Similarity={score:.2f}")
    out_dir = os.path.join(os.path.dirname(__file__), "..", "out", "visuals")
    os.makedirs(out_dir, exist_ok=True)
    out_path = os.path.join(out_dir, f"{file_name.replace('.', '_')}_match.png")
    plt.tight_layout()
    plt.savefig(out_path, dpi=300)
    plt.close()
    print(f"[VISUAL] Saved visualization → {out_path}")

def semantic_label_overlap(user_graph, candidate_graph):
    def node_to_text(d):
        return " ".join(f"{k}:{v}" for k, v in d.items() if isinstance(v, (str, int, float)))
    user_labels = [node_to_text(d) for _, d in user_graph.nodes(data=True)]
    cand_labels = [node_to_text(d) for _, d in candidate_graph.nodes(data=True)]
    if not user_labels or not cand_labels:
        return 0.0, []
    user_emb = model.encode(user_labels, convert_to_tensor=True)
    cand_emb = model.encode(cand_labels, convert_to_tensor=True)
    sim_matrix = util.cos_sim(user_emb, cand_emb).cpu().numpy()
    best_scores = np.max(sim_matrix, axis=0)
    avg_sem_match = float(np.mean(best_scores))
    pairs = []
    for i, cand_label in enumerate(cand_labels):
        user_idx = int(np.argmax(sim_matrix[:, i]))
        pairs.append((user_labels[user_idx], cand_label, float(sim_matrix[user_idx, i])))
    pairs.sort(key=lambda x: x[2], reverse=True)
    top3 = pairs[:3]
    return avg_sem_match, top3

def compute_hybrid_similarity(user_graph, candidate_graph):
    sem_overlap, top_pairs = semantic_label_overlap(user_graph, candidate_graph)
    deg_user = sorted([deg for _, deg in user_graph.degree()])
    deg_cand = sorted([deg for _, deg in candidate_graph.degree()])
    if deg_cand:
        struct_overlap = 1 - abs(sum(deg_user[:len(deg_cand)]) - sum(deg_cand)) / (sum(deg_cand) + 1)
    else:
        struct_overlap = 0
    try:
        ged = nx.graph_edit_distance(user_graph, candidate_graph, timeout=5)
        ged_norm = 1 / (1 + (ged or 0))
    except Exception:
        ged_norm = 0.3
    final_score = (0.6 * sem_overlap) + (0.25 * struct_overlap) + (0.15 * ged_norm)
    return final_score, sem_overlap, struct_overlap, ged_norm, top_pairs

def compare_graphs(user_graph, candidate_graph, name):
    score, sem_ov, struct_ov, ged_norm, top_pairs = compute_hybrid_similarity(user_graph, candidate_graph)
    # print lines kept minimal to not flood when running many comparisons
    # store entry for programmatic use
    result_entry = {
        "name": name,
        "score": float(score),
        "sem_ov": float(sem_ov),
        "struct_ov": float(struct_ov),
        "ged_norm": float(ged_norm),
        "top_pairs": top_pairs
    }
    comparison_results.append(result_entry)
    return result_entry

# ------------------------------ new orchestration & metrics ------------------------------

def extract_capec_id_from_filename(fname: str):
    # find first group of digits
    m = re.search(r'(\d+)', fname)
    return m.group(1) if m else fname

def run_all(users_dir, capec_dir, ground_truth_path=None, top_k=3, visualize_threshold=0.45):
    # load all candidate graphs once
    capec_files = [f for f in os.listdir(capec_dir) if f.lower().endswith('.gml') or f.lower().endswith('.graphml')]
    capec_graphs = []
    for cf in capec_files:
        path = os.path.join(capec_dir, cf)
        try:
            Gc = load_graph(path)
            capec_graphs.append((cf, Gc, path))
        except Exception as e:
            print(f"Failed to load CAPEC {cf}: {e}")

    user_files = [f for f in os.listdir(users_dir) if f.lower().endswith('.graphml') or f.lower().endswith('.gml')]
    if not user_files:
        print("No user graphs found in", users_dir)
        return

    # load ground truth if provided
    ground_truth = {}
    if ground_truth_path and os.path.exists(ground_truth_path):
        with open(ground_truth_path, 'r', encoding='utf-8') as f:
            ground_truth = json.load(f)
        # normalize keys if necessary (filenames)
        print(f"[INFO] Loaded ground truth for {len(ground_truth)} users from {ground_truth_path}")
    else:
        if ground_truth_path:
            print(f"[WARN] Ground truth file not found at {ground_truth_path}. Running without metrics.")
        else:
            print("[INFO] No ground truth provided. Will run and save predictions only.")

    # metrics accumulators
    total_users = 0
    top1_correct = 0
    top3_correct = 0
    mrr_sum = 0.0
    per_user_results = {}

    for uf in sorted(user_files):
        user_path = os.path.join(users_dir, uf)
        try:
            Gu = load_graph(user_path)
        except Exception as e:
            print(f"[WARN] Could not load user graph {uf}: {e}")
            continue

        total_users += 1
        # compare Gu against all capec graphs
        predictions = []
        # clear global comparison_results each user to keep it small
        comparison_results.clear()
        for cf, Gc, cpath in capec_graphs:
            entry = compare_graphs(Gu, Gc, cf)
            predictions.append({"file": cf, "score": entry["score"], "sem_ov": entry["sem_ov"], "struct_ov": entry["struct_ov"], "ged_norm": entry["ged_norm"]})
        # sort predictions
        predictions_sorted = sorted(predictions, key=lambda x: x["score"], reverse=True)
        topk = predictions_sorted[:top_k]
        top1 = topk[0] if topk else None
        topk_ids = [extract_capec_id_from_filename(x["file"]) for x in topk]

        # Save per-user result
        per_user_results[uf] = {
            "top1": top1,
            "topk": topk,
            "topk_ids": topk_ids,
            "all": predictions_sorted
        }

        # optionally visualize top1 if above threshold
        if top1 and top1["score"] >= visualize_threshold:
            try:
                visualize_match(Gu, list(Gu.nodes())[:min(15, len(Gu))], uf, top1["score"])
            except Exception as e:
                print(f"[WARN] Visualization failed for {uf}: {e}")

        # if ground truth available, evaluate this user
        if uf in ground_truth:
            true_ids = [str(x) for x in ground_truth[uf]]
            # top1 hit?
            if top1 and extract_capec_id_from_filename(top1["file"]) in true_ids:
                top1_correct += 1
                top3_correct += 1
                mrr_sum += 1.0
            else:
                # check top-k
                hit = False
                reciprocal_rank = 0.0
                for rank, pred in enumerate(predictions_sorted[:top_k], start=1):
                    if extract_capec_id_from_filename(pred["file"]) in true_ids:
                        top3_correct += 1
                        hit = True
                        reciprocal_rank = 1.0 / rank
                        mrr_sum += reciprocal_rank
                        break
                if not hit:
                    # no hit in top-k
                    mrr_sum += 0.0
        else:
            # no ground truth for this user; cannot update metrics
            pass

    # compute metrics if ground truth provided (we assume ground_truth contains a subset of users)
    users_with_gt = len([u for u in sorted(user_files) if u in ground_truth])
    results_summary = {}
    if users_with_gt > 0:
        top1_acc = top1_correct / users_with_gt
        top3_acc = top3_correct / users_with_gt
        mrr = mrr_sum / users_with_gt
        results_summary = {
            "users_tested_with_gt": users_with_gt,
            "top1_correct": top1_correct,
            "top3_correct": top3_correct,
            "top1_accuracy": top1_acc,
            "top3_accuracy": top3_acc,
            "mrr": mrr
        }
    else:
        print("[INFO] No users in ground truth — skipping metric computation.")
        results_summary = {
            "users_tested_with_gt": 0
        }

    # save results
    out_dir = os.path.join(os.path.dirname(__file__), "..", "out")
    os.makedirs(out_dir, exist_ok=True)
    out_path = os.path.join(out_dir, "results_all.json")
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump({"per_user": per_user_results, "summary": results_summary}, f, indent=2)

    # print concise summary
    print("\n=== BATCH RUN COMPLETE ===")
    print(f"Users processed: {total_users}")
    if users_with_gt > 0:
        print(f"Users with ground truth: {users_with_gt}")
        print(f"Top-1 correct: {top1_correct}  Top-1 accuracy: {results_summary['top1_accuracy']*100:.2f}%")
        print(f"Top-3 correct: {top3_correct}  Top-3 accuracy: {results_summary['top3_accuracy']*100:.2f}%")
        print(f"MRR: {results_summary['mrr']:.4f}")
    else:
        print("No ground-truth available. Predictions saved to:", out_path)
    print("Full results written to:", out_path)
    return results_summary

# ------------------------------ CLI ------------------------------
def main():
    parser = argparse.ArgumentParser(description="Run graph matcher across all users and CAPEC graphs.")
    parser.add_argument("--users", required=False, default=os.path.join(os.path.abspath(os.path.join(os.path.dirname(__file__), "..")), "out", "user_graphs"), help="Directory containing user graph files (graphml)")
    parser.add_argument("--capec", required=False, default=os.path.join(os.path.abspath(os.path.join(os.path.dirname(__file__), "..")), "out", "capec_graphs"), help="Directory containing CAPEC graphs (gml)")
    parser.add_argument("--ground_truth", required=False, help="JSON file mapping user filenames to list of true CAPEC ids (optional). See README for format.")
    parser.add_argument("--topk", type=int, default=3, help="Top-k to evaluate (default 3)")
    args = parser.parse_args()

    users_dir = args.users
    capec_dir = args.capec
    gt_path = args.ground_truth

    print(f"[RUN] Users dir: {users_dir}")
    print(f"[RUN] CAPEC dir: {capec_dir}")
    if gt_path:
        print(f"[RUN] Ground truth: {gt_path}")
    run_all(users_dir, capec_dir, ground_truth_path=gt_path, top_k=args.topk)

if __name__ == "__main__":
    main()
