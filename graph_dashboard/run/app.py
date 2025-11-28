"""import os
import json
from flask import Flask, render_template, request
from werkzeug.utils import secure_filename
from graph_matcher import load_graph, compare_graphs
import networkx as nx

# ---------------- CONFIG ----------------
BASE_PATH = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "out"))
CANDIDATE_DIR = os.path.join(BASE_PATH, "capec_graphs")
RICH_JSON_PATH = os.path.join(BASE_PATH, "capec_candidates_rich.json")
UPLOAD_DIR = os.path.join(BASE_PATH, "user_graphs")

os.makedirs(UPLOAD_DIR, exist_ok=True)

# Load CAPEC metadata
with open(RICH_JSON_PATH, "r", encoding="utf-8") as f:
    capec_details = {entry["capec_id"]: entry for entry in json.load(f)}

# Flask init
app = Flask(__name__)
app.config["UPLOAD_FOLDER"] = UPLOAD_DIR

# ---------------- ROUTES ----------------
@app.route("/", methods=["GET", "POST"])
def index():
    if request.method == "POST":
        file = request.files.get("file")
        if file and file.filename.endswith(".graphml"):
            filename = secure_filename(file.filename)
            path = os.path.join(app.config["UPLOAD_FOLDER"], filename)
            file.save(path)

            # Compare uploaded graph with CAPEC candidates
            user_graph = load_graph(path)
            results = {}

            for file_name in os.listdir(CANDIDATE_DIR):
                if not file_name.endswith(".gml"):
                    continue
                candidate_graph = load_graph(os.path.join(CANDIDATE_DIR, file_name))
                score = compare_graphs(user_graph, candidate_graph, file_name)
                results[file_name] = score

            # Pick top 3 matches
            top_matches = sorted(results.items(), key=lambda x: x[1], reverse=True)[:3]

            enriched = []
            for fname, sc in top_matches:
                capec_id = fname.split("_")[1].split(".")[0] if "_" in fname else fname
                details = capec_details.get(capec_id)
                enriched.append({
                    "file": fname,
                    "capec_id": capec_id,
                    "similarity": round(sc * 100, 2),
                    "details": details
                })

            return render_template("results.html", matches=enriched)

    return render_template("index.html")


# ---------------- MAIN ----------------
if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5000, debug=True)

"""


import os
import json
import math
from flask import Flask, render_template, request, send_from_directory, abort, url_for
from werkzeug.utils import secure_filename
from graph_matcher import load_graph, compare_graphs
import networkx as nx
from concurrent.futures import ThreadPoolExecutor, as_completed
import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt

BASE_PATH = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "out"))
CANDIDATE_DIR = os.path.join(BASE_PATH, "capec_graphs")
RICH_JSON_PATH = os.path.join(BASE_PATH, "capec_candidates_rich.json")
UPLOAD_DIR = os.path.join(BASE_PATH, "user_graphs")
TEMP_IMG_DIR = os.path.join(BASE_PATH, "temp_images")
VISUALS_DIR = os.path.join(BASE_PATH, "visuals")  

os.makedirs(UPLOAD_DIR, exist_ok=True)
os.makedirs(TEMP_IMG_DIR, exist_ok=True)
os.makedirs(VISUALS_DIR, exist_ok=True)

with open(RICH_JSON_PATH, "r", encoding="utf-8") as f:
    capec_details = {entry["capec_id"]: entry for entry in json.load(f)}

app = Flask(__name__)
app.config["UPLOAD_FOLDER"] = UPLOAD_DIR
app.config["CANDIDATE_DIR"] = CANDIDATE_DIR
app.config["TEMP_IMG_DIR"] = TEMP_IMG_DIR
app.config["VISUALS_DIR"] = VISUALS_DIR

def safe_list_candidate_files():
    try:
        return [fn for fn in os.listdir(CANDIDATE_DIR) if fn.lower().endswith(".gml")]
    except Exception:
        return []

def _draw_graph_to_png(graph_path, out_path, title=None, node_limit=400, label_limit=120):
    """
    Create a PNG from a graph (.gml or .graphml). Add node labels when graph is small enough.
    Returns path to the saved PNG.
    """
    try:
        if graph_path.lower().endswith(".graphml"):
            G = nx.read_graphml(graph_path)
        else:
            G = nx.read_gml(graph_path)
    except Exception:
   
        try:
            with open(graph_path, "r", encoding="utf-8", errors="ignore") as fh:
                lines = fh.read().splitlines()
            G = nx.parse_edgelist(lines)
        except Exception:
            fig = plt.figure(figsize=(6, 4))
            fig.text(0.5, 0.5, f"Unable to render\n{os.path.basename(graph_path)}",
                     ha="center", va="center", fontsize=12)
            fig.savefig(out_path, bbox_inches="tight")
            plt.close(fig)
            return out_path

    if G.number_of_nodes() > node_limit:
        deg = sorted(G.degree, key=lambda x: x[1], reverse=True)
        top_nodes = [n for n, _ in deg[:node_limit]]
        G = G.subgraph(top_nodes).copy()

    # Draw
    fig, ax = plt.subplots(figsize=(8, 6))
    ax.set_title(title or os.path.basename(graph_path))
    ax.axis("off")

    try:
        pos = nx.spring_layout(G, seed=42)
    except Exception:
        pos = None

    try:
        nx.draw_networkx_nodes(G, pos, node_size=80, linewidths=0.2, ax=ax)
        nx.draw_networkx_edges(G, pos, alpha=0.6, ax=ax)
        if G.number_of_nodes() <= label_limit:
            labels = {}
            for n, data in G.nodes(data=True):
                lab = None
                if isinstance(data, dict):
                    lab = data.get("label") or data.get("name") or data.get("id")
                if lab is None:
                    lab = str(n)
                labels[n] = str(lab)
            nx.draw_networkx_labels(G, pos, labels=labels, font_size=8, ax=ax)
    except Exception:
        fig.clear()
        fig = plt.figure(figsize=(6, 4))
        fig.text(0.5, 0.5, f"Rendered as text (drawing failed)\n{os.path.basename(graph_path)}",
                 ha="center", va="center", fontsize=10)

    fig.savefig(out_path, bbox_inches="tight")
    plt.close(fig)
    return out_path

def run_compare_for_candidate(user_graph, candidate_path, candidate_name):
    res = {"score": 0.0, "sem_ov": None, "struct_ov": None, "ged_norm": None, "top_pairs": None, "debug": None, "error": None}
    try:
        capec_graph = load_graph(candidate_path)
        out = compare_graphs(user_graph, capec_graph, candidate_name)
        if isinstance(out, dict):
            res.update(out)
        elif isinstance(out, (float, int)):
            res["score"] = float(out)
    except Exception as e:
        res["error"] = str(e)
    return res


@app.route("/", methods=["GET", "POST"])
def index():
    if request.method == "POST":
        file = request.files.get("file")
        if file and (file.filename.lower().endswith(".graphml")):
            filename = secure_filename(file.filename)
            path = os.path.join(app.config["UPLOAD_FOLDER"], filename)
            file.save(path)

            try:
                user_graph = load_graph(path)
            except Exception as ex:
                return f"Failed to load uploaded graph: {ex}", 400

            results = {}
            candidate_files = safe_list_candidate_files()

            max_workers = min(8, (os.cpu_count() or 4) * 2)
            with ThreadPoolExecutor(max_workers=max_workers) as ex:
                future_map = {}
                for fname in candidate_files:
                    candidate_path = os.path.join(CANDIDATE_DIR, fname)
                    future = ex.submit(run_compare_for_candidate, user_graph, candidate_path, fname)
                    future_map[future] = fname

                for fut in as_completed(future_map):
                    fname = future_map[fut]
                    try:
                        results[fname] = fut.result()
                    except Exception as e:
                        results[fname] = {"score": 0.0, "error": str(e)}

            # choose top 3 by score
            top_matches = sorted(results.items(), key=lambda x: x[1].get("score", 0.0), reverse=True)[:3]

            enriched = []
            for fname, out in top_matches:
                capec_id = fname.split("_")[1].split(".")[0] if "_" in fname else fname
                details = capec_details.get(capec_id, {})

                disp_name = details.get("name") if details else None
                description = details.get("description")
                severity = details.get("severity")
                likelihood = details.get("likelihood")
                related_attack_patterns = details.get("related_attack_patterns", [])
                consequences = details.get("consequences", [])
                mitigations = details.get("mitigations", [])
                related_weaknesses = details.get("related_weaknesses", [])

                enriched.append({
                    "file": fname,
                    "capec_id": capec_id,
                    "name": disp_name or fname,
                    "description": description,
                    "severity": severity,
                    "likelihood": likelihood,
                    "related_attack_patterns": related_attack_patterns,
                    "consequences": consequences,
                    "mitigations": mitigations,
                    "related_weaknesses": related_weaknesses,
        
                    "sem_ov": out.get("sem_ov"),
                    "struct_ov": out.get("struct_ov"),
                    "ged_norm": out.get("ged_norm"),
                    "top_pairs": out.get("top_pairs"),
                    "score": out.get("score", 0.0),
                    "compare_error": out.get("error"),
                    "debug": out.get("debug"),
         
                    "user_graph": filename,
                    "capec_graph": fname
                })

            return render_template("results.html", matches=enriched)

    return render_template("index.html")


@app.route("/view")
def view_graphs():
    """
    Show three images:
      - user graph (rendered PNG)
      - capec graph (rendered PNG)
      - visualization image saved by graph_matcher.py under out/visuals (if available)
    Query params: user=<uploaded filename>&capec=<candidate filename>
    """
    user_fn = request.args.get("user")
    capec_fn = request.args.get("capec")
    if not user_fn or not capec_fn:
        return "Missing parameters 'user' and 'capec'", 400

    user_fn_s = secure_filename(user_fn)
    capec_fn_s = secure_filename(capec_fn)

    user_path = os.path.join(app.config["UPLOAD_FOLDER"], user_fn_s)
    capec_path = os.path.join(app.config["CANDIDATE_DIR"], capec_fn_s)

    if not os.path.exists(user_path) or not os.path.exists(capec_path):
        return "One or both graph files are missing on server.", 404

    user_img_name = f"user_{user_fn_s}.png"
    capec_img_name = f"capec_{capec_fn_s}.png"
    user_img_path = os.path.join(app.config["TEMP_IMG_DIR"], user_img_name)
    capec_img_path = os.path.join(app.config["TEMP_IMG_DIR"], capec_img_name)

    _draw_graph_to_png(user_path, user_img_path, title=f"User: {user_fn_s}")
    _draw_graph_to_png(capec_path, capec_img_path, title=f"CAPEC: {capec_fn_s}")

    vis_img_name = None
    try:
  
        capec_id = capec_fn_s.split("_")[1].split(".")[0] if "_" in capec_fn_s else os.path.splitext(capec_fn_s)[0]
        for vfn in os.listdir(app.config["VISUALS_DIR"]):
            low = vfn.lower()
            if capec_id.lower() in low or os.path.splitext(capec_fn_s)[0].lower() in low:
                
                vis_img_name = vfn
                break
    except Exception:
        vis_img_name = None

    vis_img_url = None
    if vis_img_name:
        src = os.path.join(app.config["VISUALS_DIR"], vis_img_name)
        dest_name = f"vis_{os.path.basename(vis_img_name)}"
        dest = os.path.join(app.config["TEMP_IMG_DIR"], dest_name)
        try:
            with open(src, "rb") as r, open(dest, "wb") as w:
                w.write(r.read())
            vis_img_url = url_for("temp_image", filename=dest_name)
        except Exception:
            vis_img_url = None

    user_img_url = url_for("temp_image", filename=user_img_name)
    capec_img_url = url_for("temp_image", filename=capec_img_name)

    return render_template("view_graphs.html",
                           user_img=user_img_url, capec_img=capec_img_url,
                           vis_img=vis_img_url, user_name=user_fn_s, capec_name=capec_fn_s)


@app.route("/temp_images/<path:filename>")
def temp_image(filename):
    safe_fn = secure_filename(filename)
    path = app.config["TEMP_IMG_DIR"]
    if not os.path.exists(os.path.join(path, safe_fn)):
        abort(404)
    return send_from_directory(path, safe_fn)


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5000, debug=True)
