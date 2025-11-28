"""import os
import math
import networkx as nx
from networkx.algorithms import isomorphism
import matplotlib.pyplot as plt
import numpy as np
from sentence_transformers import SentenceTransformer, util

#MODEL
print("[INIT] Loading semantic model (MiniLM)...")
model = SentenceTransformer("all-MiniLM-L6-v2")

#NORMALIZATION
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

#LOADING
def load_graph(path: str) -> nx.Graph:
    if path.endswith(".gml"):
        G = nx.read_gml(path)
    elif path.endswith(".graphml"):
        G = nx.read_graphml(path)
    else:
        raise ValueError(f"Unsupported graph format: {path}")
    for n, data in G.nodes(data=True):
        label = data.get("label") or str(n)
        data["label"] = normalize_label(label)
    return G

#VISUALIZATION
def visualize_match(user_graph, highlighted_nodes, file_name, score):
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
    out_path = os.path.join(out_dir, f"{file_name.replace('.','_')}_match.png")
    plt.tight_layout()
    plt.savefig(out_path, dpi=300)
    plt.close()
    print(f"[VISUAL] Saved visualization → {out_path}")

#SEMANTIC OVERLAP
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

    # take top similarity per CAPEC node
    best_scores = np.max(sim_matrix, axis=0)
    avg_sem_match = float(np.mean(best_scores))

    # find top 3 semantic alignments
    pairs = []
    for i, cand_label in enumerate(cand_labels):
        user_idx = int(np.argmax(sim_matrix[:, i]))
        pairs.append((user_labels[user_idx], cand_label, sim_matrix[user_idx, i]))
    pairs.sort(key=lambda x: x[2], reverse=True)
    top3 = pairs[:3]

    return avg_sem_match, top3


#HYBRID SIMILARITY
def compute_hybrid_similarity(user_graph, candidate_graph):
    # Semantic node label similarity (core NLP metric)
    sem_overlap, top_pairs = semantic_label_overlap(user_graph, candidate_graph)

    # Structural similarity (degree distribution)
    deg_user = sorted([deg for _, deg in user_graph.degree()])
    deg_cand = sorted([deg for _, deg in candidate_graph.degree()])
    if deg_cand:
        struct_overlap = 1 - abs(sum(deg_user[:len(deg_cand)]) - sum(deg_cand)) / (sum(deg_cand) + 1)
    else:
        struct_overlap = 0

    # Graph Edit Distance (inverse normalization)
    try:
        ged = nx.graph_edit_distance(user_graph, candidate_graph, timeout=5)
        ged_norm = 1 / (1 + (ged or 0))
    except Exception:
        ged_norm = 0.3

    final_score = (0.6 * sem_overlap) + (0.25 * struct_overlap) + (0.15 * ged_norm)
    return final_score, sem_overlap, struct_overlap, ged_norm, top_pairs

#MAIN COMPARISON
def compare_graphs(user_graph, candidate_graph, name):
    score, sem_ov, struct_ov, ged_norm, top_pairs = compute_hybrid_similarity(user_graph, candidate_graph)

    print(f"\nCandidate: {name}")
    print(f"  Semantic label overlap: {sem_ov*100:.1f}%")
    print("\n  Top semantic node alignments:")
    for u, c, s in top_pairs:
        print(f"    user: '{u}' was matched to capec: '{c}'  ({s:.2f})")

    print(f"\n  Structural similarity: {struct_ov*100:.1f}%")
    print(f"  Normalized GED score: {ged_norm*100:.1f}%")
    print(f"  Final similarity: {score*100:.1f}%")

    if score >= 0.45:
        print(f"Possible behavioral match detected → {name}")
        visualize_match(user_graph, list(user_graph.nodes())[:min(15, len(user_graph))], name, score)
    elif score >= 0.3:
        print(f"Weak but relevant semantic resemblance → {name}")
    else:
        print(f" Low similarity, unlikely match.")
    return score


def main():
    base_path = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "out"))
    user_graph_path = os.path.join(base_path, "user_graphs", "sequence_action_star_user_25.graphml")
    candidate_dir = os.path.join(base_path, "graph_candidates")

    user_graph = load_graph(user_graph_path)
    print(f"Loaded user graph: {user_graph_path} | Nodes: {len(user_graph.nodes())}")

    results = {}
    for file in os.listdir(candidate_dir):
        if not (file.endswith(".gml") or file.endswith(".graphml")) or "user" in file:
            continue
        candidate_graph = load_graph(os.path.join(candidate_dir, file))
        score = compare_graphs(user_graph, candidate_graph, file)
        results[file] = score

    print("\nTOP 3 POTENTIAL MATCHES (Higher Similarity Match)")
    top3 = sorted(results.items(), key=lambda x: x[1], reverse=True)[:3]
    for i, (fname, sc) in enumerate(top3, 1):
        print(f"{i}. {fname:<25}  Similarity = {sc*100:.1f}%")

if __name__ == "__main__":
    main()
"""



import os
import math
import networkx as nx
from networkx.algorithms import isomorphism
import matplotlib.pyplot as plt
import numpy as np
from sentence_transformers import SentenceTransformer, util

# MODEL
print("[INIT] Loading semantic model (MiniLM)...")
model = SentenceTransformer("all-MiniLM-L6-v2")

# GLOBAL STORAGE for results (used by Flask)
comparison_results = []

# NORMALIZATION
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

# LOADING
def load_graph(path: str) -> nx.Graph:
    if path.endswith(".gml"):
        G = nx.read_gml(path)
    elif path.endswith(".graphml"):
        G = nx.read_graphml(path)
    else:
        raise ValueError(f"Unsupported graph format: {path}")
    for n, data in G.nodes(data=True):
        label = data.get("label") or str(n)
        data["label"] = normalize_label(label)
    return G

# VISUALIZATION
def visualize_match(user_graph, highlighted_nodes, file_name, score):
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

# SEMANTIC OVERLAP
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
        pairs.append((user_labels[user_idx], cand_label, sim_matrix[user_idx, i]))
    pairs.sort(key=lambda x: x[2], reverse=True)
    top3 = pairs[:3]

    return avg_sem_match, top3

# HYBRID SIMILARITY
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

# MAIN COMPARISON
def compare_graphs(user_graph, candidate_graph, name):
    score, sem_ov, struct_ov, ged_norm, top_pairs = compute_hybrid_similarity(user_graph, candidate_graph)

    print(f"\nCandidate: {name}")
    print(f"  Semantic label overlap: {sem_ov*100:.1f}%")
    print("  Top semantic node alignments:")
    for u, c, s in top_pairs:
        print(f"    user: '{u}' matched to capec: '{c}' ({s:.2f})")
    print(f"  Structural similarity: {struct_ov*100:.1f}%")
    print(f"  Normalized GED score: {ged_norm*100:.1f}%")
    print(f"  Final similarity: {score*100:.1f}%")

    # Visualization for higher scores
    if score >= 0.45:
        visualize_match(user_graph, list(user_graph.nodes())[:min(15, len(user_graph))], name, score)
    elif score >= 0.3:
        print(f"Weak semantic resemblance → {name}")
    else:
        print(f"Low similarity → {name}")

    # Store in global results
    result_entry = {
        "name": name,
        "score": score,
        "sem_ov": sem_ov,
        "struct_ov": struct_ov,
        "ged_norm": ged_norm,
        "top_pairs": top_pairs
    }
    comparison_results.append(result_entry)

    return result_entry  # Flask will receive this dictionary

def main():
    base_path = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "out"))
    user_graph_path = os.path.join(base_path, "user_graphs", "sequence_action_star_user_25.graphml")
    candidate_dir = os.path.join(base_path, "capec_graphs")

    user_graph = load_graph(user_graph_path)
    print(f"Loaded user graph: {user_graph_path} | Nodes: {len(user_graph.nodes())}")

    results = {}
    for file in os.listdir(candidate_dir):
        if not (file.endswith(".gml") or file.endswith(".graphml")) or "user" in file:
            continue
        candidate_graph = load_graph(os.path.join(candidate_dir, file))
        out = compare_graphs(user_graph, candidate_graph, file)
        results[file] = out["score"]

    print("\nTOP 3 POTENTIAL MATCHES")
    top3 = sorted(results.items(), key=lambda x: x[1], reverse=True)[:3]
    for i, (fname, sc) in enumerate(top3, 1):
        print(f"{i}. {fname:<25}  Similarity = {sc*100:.1f}%")

if __name__ == "__main__":
    main()
