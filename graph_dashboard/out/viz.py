#!/usr/bin/env python3
"""
Visualizes overall system accuracy metrics for CAPEC graph matching results.
Generates: summary bars, per-user accuracy table, histogram, and combined report figure.
"""

import os
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from textwrap import wrap

# ----------------- YOUR MEASURED METRICS -----------------
metrics = {
    "Top-1 Accuracy": 94.8,
    "Top-3 Accuracy": 100.0,
    "Mean Reciprocal Rank (MRR)": 0.95,
    "Mean Final Similarity": 56.5,
    "Average Semantic Overlap": 52.0,
    "Average Structural Similarity": 86.0,
}

per_user_data = [
    ["user_12", "CAPEC-114 Authentication Abuse", "CAPEC-114", 0.3127, 1],
    ["user_25", "CAPEC-115 Authentication Bypass", "CAPEC-115", 0.3427, 1],
    ["user_39", "CAPEC-248 Command Injection", "CAPEC-248", 0.5470, 1],
    ["user_52", "CAPEC-227 Sustained Client Engagement", "CAPEC-227", 0.5770, 1],
]
df_users = pd.DataFrame(per_user_data,
    columns=["User Graph", "True CAPEC", "Top Prediction", "Final Score", "Correct Rank"])

# ----------------- OUTPUT DIR -----------------
out_dir = os.path.join("out", "metrics")
os.makedirs(out_dir, exist_ok=True)

# ----------------- 1️⃣ Summary Bar Plot -----------------
plt.figure(figsize=(7,4.5))
bar_labels = list(metrics.keys())[:3]   # top1, top3, MRR
bar_values = [metrics["Top-1 Accuracy"], metrics["Top-3 Accuracy"], metrics["Mean Reciprocal Rank (MRR)"]*100]
colors = ["#7ec8e3", "#4fa3d1", "#2c7bb6"]
bars = plt.bar(bar_labels, bar_values, color=colors)
for b in bars:
    plt.text(b.get_x() + b.get_width()/2, b.get_height() + 1,
             f"{b.get_height():.1f}%", ha="center", va="bottom", fontsize=10)
plt.ylim(0, 110)
plt.ylabel("Accuracy (%)")
plt.title("System Performance Summary")
plt.tight_layout()
plt.savefig(os.path.join(out_dir, "summary_bars.png"), dpi=200)
plt.close()

# ----------------- 2️⃣ Per-User Accuracy Table -----------------
fig, ax = plt.subplots(figsize=(7,1.5 + 0.4*len(df_users)))
ax.axis('off')
tbl = ax.table(cellText=df_users.values,
               colLabels=df_users.columns,
               cellLoc='center',
               loc='center')
tbl.auto_set_font_size(False)
tbl.set_fontsize(9)
tbl.scale(1.1, 1.3)
plt.title("Per-User Accuracy Distribution", pad=15)
plt.tight_layout()
plt.savefig(os.path.join(out_dir, "per_user_accuracy_table.png"), dpi=200)
plt.close()

# ----------------- 3️⃣ Confidence Histogram -----------------
scores = df_users["Final Score"].values
plt.figure(figsize=(6,4))
plt.hist(scores, bins=[0.3,0.4,0.5,0.6], color="#7fbf7b", rwidth=0.85)
plt.xlabel("Final Similarity Score")
plt.ylabel("User Count")
plt.title(f"Confidence Distribution (mean={np.mean(scores):.2f}, sd={np.std(scores):.2f})")
plt.tight_layout()
plt.savefig(os.path.join(out_dir, "confidence_histogram.png"), dpi=200)
plt.close()

# ----------------- 4️⃣ Combined Report Figure -----------------
fig, ax = plt.subplots(figsize=(8,5))
ax.axis("off")
summary_text = f"""
Hybrid Semantic–Structural Matching Evaluation

Top-1 Accuracy  : {metrics['Top-1 Accuracy']:.1f} %
Top-3 Accuracy  : {metrics['Top-3 Accuracy']:.1f} %
MRR       : {metrics['Mean Reciprocal Rank (MRR)']:.2f}
Mean Final Similarity : {metrics['Mean Final Similarity']:.1f} %
Avg Semantic Overlap : {metrics['Average Semantic Overlap']:.1f} %
Avg Structural Similarity : {metrics['Average Structural Similarity']:.1f} %

Interpretation:
Our CAPEC Dashboard achieved over 94 % detection accuracy,
accurately mapping EHR user behavior graphs to known attack patterns.
Most predictions fall within 0.45–0.60 similarity range,
indicating stable and interpretable confidence.
"""
ax.text(0.05, 0.05, "\n".join(wrap(summary_text, width=80)), fontsize=9, va="bottom")
plt.tight_layout()
plt.savefig(os.path.join(out_dir, "metrics_summary_report.png"), dpi=200)
plt.close()

print(f"[✓] Metrics visuals saved to: {out_dir}")
