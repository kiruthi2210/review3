import os, json, re
import networkx as nx
from sentence_transformers import SentenceTransformer, util

print("[INIT] Loading semantic model (MiniLM)...")
model = SentenceTransformer("all-MiniLM-L6-v2")

BASE_PATH = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "out"))
USER_DIR = os.path.join(BASE_PATH, "user_graphs")
CANDIDATE_JSON = os.path.join(BASE_PATH, "capec_candidates_rich.json")
OUT_PATH = os.path.join(BASE_PATH, "ground_truth.json")

with open(CANDIDATE_JSON, "r", encoding="utf-8") as f:
    capec_data = json.load(f)

capec_texts = {
    c["capec_id"]: (c.get("name", "") + " " + c.get("description", "")).lower()
    for c in capec_data
}

def extract_keywords(G):
    words = []
    for _, d in G.nodes(data=True):
        for v in d.values():
            if isinstance(v, str):
                words += re.findall(r"[a-zA-Z0-9_]+", v.lower())
    return list(set(words))

def keyword_overlap(keywords, capec_text):
    overlap = sum(1 for k in keywords if k in capec_text)
    return overlap / max(len(keywords), 1)

def semantic_overlap(text, capec_text):
    emb = model.encode([text, capec_text], convert_to_tensor=True)
    return float(util.cos_sim(emb[0], emb[1]).item())

def detect_attack(user_graph):
    G = nx.read_graphml(user_graph)
    keywords = extract_keywords(G)
    text = " ".join(keywords)
    best = {"capec": None, "score": 0, "sem": 0, "kw": 0}

    for capec_id, desc in capec_texts.items():
        kw = keyword_overlap(keywords, desc)
        sem = semantic_overlap(text, desc)
        combined = 0.6 * sem + 0.4 * kw
        if combined > best["score"]:
            best.update({"capec": capec_id, "score": combined, "sem": sem, "kw": kw})

    attack = best["score"] >= 0.35  # lowered & hybrid threshold
    return {
        "attack_present": attack,
        "capec_reference": [best["capec"]] if attack else [],
        "semantic_score": round(best["sem"], 3),
        "keyword_overlap": round(best["kw"], 3),
        "hybrid_score": round(best["score"], 3)
    }

results = {}
for file in os.listdir(USER_DIR):
    if file.endswith(".graphml"):
        print(f"[CHECK] {file}")
        res = detect_attack(os.path.join(USER_DIR, file))
        results[file] = res
        print(f" → Attack={res['attack_present']}, CAPEC={res['capec_reference']}, Score={res['hybrid_score']}")

with open(OUT_PATH, "w") as f:
    json.dump(results, f, indent=2)

print(f"\n✅ Ground truth written to {OUT_PATH}")
