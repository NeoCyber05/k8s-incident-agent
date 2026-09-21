"""FC-ADL: Functional Connectivity Microservice Anomaly Detection and Localisation.

Reproduces the core algorithms from FC-ADL (CNSM 2024):
- Rolling window functional connectivity with tapered window weighting.
- Resolvent graph diffusion / affinity matrix via sparse LU factorization.
- HDBSCAN state clustering and changepoint identification.
- Graph differential random-walk root cause localization.
"""

from __future__ import annotations

from collections import defaultdict
from copy import deepcopy
import random
import time
from typing import Any, Dict, List, Optional, Tuple

import networkx as nx
import numpy as np
import pandas as pd
import scipy.sparse as sp
import scipy.sparse.linalg as spla
from scipy.stats import spearmanr

try:
    # Prefer scikit-learn's built-in HDBSCAN (stable, pure Python/Cython wheel on Windows)
    from sklearn.cluster import HDBSCAN
except ImportError:  # pragma: no cover
    try:
        import hdbscan
        HDBSCAN = hdbscan.HDBSCAN
    except ImportError:
        HDBSCAN = None  # type: ignore[assignment, misc]


def win_shape(w: int, w_shape: str = "tapered") -> np.ndarray:
    """Generate window weighting array.

    Parameters:
    - w: window size (length)
    - w_shape: 'square' (uniform) or 'tapered' (exponential decay)
    """
    if w_shape == "square":
        return np.ones((w, 1)) / max(w, 1)

    elif w_shape == "tapered":
        theta = np.round(w / 3)
        if theta <= 0:
            return np.ones((w, 1)) / max(w, 1)
        w0 = (1 - np.exp(-1 / theta)) / (1 - np.exp(-w / theta))
        exps = np.exp(np.arange(-w + 1, 1) / theta)
        return (w0 * exps).reshape(w, 1)

    else:
        raise ValueError(f"Unknown window shape: {w_shape}")


def weightedcorrs(X: np.ndarray, w: np.ndarray) -> np.ndarray:
    """Compute weighted Pearson correlation matrix over time-series block X."""
    dt, N = np.shape(X)
    temp = X - np.tile(np.dot(w.T, X), (dt, 1))
    temp = np.dot(temp.T, (temp * np.tile(w, (1, N))))
    temp = 0.5 * (temp + temp.T)
    R = np.diag(temp)
    R = R.reshape(len(R), 1)
    denom = np.sqrt(np.dot(R, R.T))
    denom[denom == 0] = 1e-12
    R_mat = temp / denom
    return R_mat


def rolling_window(
    X: np.ndarray,
    w_size: int,
    w_shape: str = "tapered",
    step: int = 1,
    thr: float = 0.1,
    type_thr: Any = False,
    corr: str = "pearsons",
) -> Dict[int, np.ndarray]:
    """Compute correlation matrices over sliding windows of X.

    Parameters:
    - X: (n_samples, n_vars) time series array
    - w_size: sliding window size
    - w_shape: 'tapered' or 'square'
    - step: step size between windows
    - thr: threshold for filtering weak correlations
    - type_thr: thresholding scheme (False for simple absolute threshold, or 'pos', 'neg')
    - corr: 'pearsons' or 'spearmans'
    """
    data_len, n_vars = X.shape
    r_dict: Dict[int, np.ndarray] = {}

    w_weights = win_shape(w_size, w_shape) if corr == "pearsons" else None

    for w in range(0, int(data_len - w_size), step):
        block = X[w : w + w_size, :]

        # 1) Compute correlation matrix
        if corr == "pearsons":
            corr_mat = weightedcorrs(block, w_weights)

        elif corr == "spearmans":
            corr_mat = np.eye(n_vars)
            for i in range(n_vars):
                for j in range(i + 1, n_vars):
                    rho, _ = spearmanr(block[:, i], block[:, j])
                    corr_mat[i, j] = corr_mat[j, i] = rho
        else:
            raise ValueError(f"Unknown corr method: {corr}")

        # 2) Clean NaNs & enforce self-correlation = 1.0
        corr_mat = np.nan_to_num(corr_mat, nan=0.0)
        np.fill_diagonal(corr_mat, 1.0)

        # 3) Thresholding
        if type_thr is False:
            mask = np.abs(corr_mat) < thr
            corr_mat[mask] = 0.0
        elif type_thr == "neg":
            corr_mat[corr_mat > -thr] = 0.0
        elif type_thr == "pos":
            corr_mat[corr_mat < thr] = 0.0
        else:
            mask = np.abs(corr_mat) < thr
            corr_mat[mask] = 0.0

        r_dict[w] = corr_mat

    return r_dict


def compute_affinity_matrix(A: np.ndarray, eps: float = 1e-2) -> np.ndarray:
    """Compute resolvent graph diffusion / affinity matrix.

    S = (I + eps^2 D - eps A)^(-1)
    where D = diag(sum(A, axis=1)), solved via sparse LU factorization.
    """
    n = A.shape[0]
    deg = A.sum(axis=1)
    D = sp.diags(deg, format="csc")
    I = sp.eye(n, format="csc")
    M = I + (eps**2) * D - eps * sp.csc_matrix(A)

    factor = spla.factorized(M)
    S = np.zeros((n, n))
    for i in range(n):
        e = np.zeros(n)
        e[i] = 1.0
        S[:, i] = factor(e)
    return S


def detect_fcadl(
    df: pd.DataFrame,
    win: int = 360,
    step: int = 1,
    thr: float = 0.1,
    eps: float = 1e-2,
    min_samples: int = 5,
    min_cluster_size: Optional[int] = None,
    diff_threshold: float = 1e-3,
) -> Tuple[List[int], Optional[int], List[int], Dict[int, np.ndarray], float]:
    """Execute FC-ADL anomaly detection on multivariate time series DataFrame.

    Returns:
    - anomaly_sequence: list of 0/1 labels of length (n_windows)
    - changepoint: index of first detected anomaly changepoint (or None)
    - cluster_labels: list of cluster labels assigned by HDBSCAN
    - r_dict: rolling correlation matrices dictionary
    - execution_time: duration in seconds
    """
    if HDBSCAN is None:
        raise RuntimeError(
            "Neither scikit-learn's HDBSCAN nor hdbscan is installed. "
            "Please ensure scikit-learn>=1.3.0 is installed."
        )

    start = time.time()

    # 1. Preprocessing: replace 0 with NaN, interpolate, ffill, bfill
    df_zero_na = df.replace(0, np.nan)
    df_interpolated = df_zero_na.interpolate(method="linear", axis=0, limit_direction="both")
    df_imputed = df_interpolated.ffill().bfill()

    # First-order difference for stationarity
    df_diff = df_imputed.diff().iloc[1:]

    data_arr = np.array(df_diff, dtype=float)
    data_arr = np.nan_to_num(data_arr, nan=0.0)
    data_arr[np.where(np.abs(data_arr) < diff_threshold)] = 0.0

    n_samples, n_vars = data_arr.shape
    if n_samples < 10 or n_vars < 2:
        # Too few samples or variables to form functional connectivity
        total_t = time.time() - start
        return [], None, [], {}, total_t

    # Adapt window size if data length is smaller than requested window
    actual_win = win
    if n_samples <= actual_win:
        actual_win = max(5, n_samples // 2)

    # 2. Rolling window functional connectivity
    r_dict = rolling_window(
        data_arr,
        w_size=actual_win,
        w_shape="tapered",
        step=step,
        thr=thr,
        type_thr=False,
        corr="pearsons",
    )

    if not r_dict:
        total_t = time.time() - start
        return [], None, [], {}, total_t

    # 3. Shift correlations to positive domain for adjacency
    r_pos = {w: deepcopy(corr) + 1.0 for w, corr in r_dict.items()}

    # 4. Compute affinity matrix per window
    S_dict = {w: compute_affinity_matrix(A, eps=eps) for w, A in r_pos.items()}
    all_windows = list(r_pos.keys())

    # 5. Embedding / Flattening
    S_sqrt = np.stack([np.sqrt(np.maximum(0, S_dict[w])) for w in all_windows], axis=0)
    n_w, m, _ = S_sqrt.shape
    S_flat = S_sqrt.reshape(n_w, m * m)

    # 6. HDBSCAN clustering
    resolved_min_cluster_size = min_cluster_size or max(5, max(1, len(r_pos) // 5))
    clusterer = HDBSCAN(
        min_cluster_size=resolved_min_cluster_size,
        min_samples=min(min_samples, resolved_min_cluster_size),
        metric="euclidean",
        copy=True,
    )

    labels = clusterer.fit_predict(S_flat)
    arr = np.array(labels)

    # 7. Changepoint detection
    # Both neighbors must be non -1 (not noise) and have different cluster labels
    mask = (arr[:-1] != -1) & (arr[1:] != -1)
    idxs = np.where((arr[:-1] != arr[1:]) & mask)[0]
    changepoint = int(idxs[0]) if idxs.size else None

    if changepoint is not None:
        anomaly_sequence = ([0] * changepoint) + ([1] * (len(labels) - changepoint))
    else:
        anomaly_sequence = [0] * len(labels)

    total_t = time.time() - start
    return anomaly_sequence, changepoint, labels.tolist(), r_dict, total_t


def weighted_random_walk(
    graph: nx.Graph,
    start_node: Any,
    walk_length: int = 10,
    weight: str = "weight",
) -> List[Any]:
    """Perform a single weighted random walk starting from a given node."""
    path = [start_node]
    for _ in range(walk_length - 1):
        current_node = path[-1]
        neighbors = list(graph.neighbors(current_node))
        if not neighbors:
            break

        weights = np.array([max(0.0, float(graph[current_node][nbr].get(weight, 1.0))) for nbr in neighbors])
        weight_sum = weights.sum()
        if weight_sum <= 0:
            probabilities = np.ones(len(neighbors)) / len(neighbors)
        else:
            probabilities = weights / weight_sum

        next_node = random.choices(neighbors, weights=probabilities, k=1)[0]
        path.append(next_node)

    return path


def characterize_nodes_weighted(
    graph: nx.Graph,
    walk_length: int = 10,
    num_walks: int = 50,
    weight: str = "weight",
) -> Dict[Any, Dict[Any, float]]:
    """Characterize all nodes in the graph using weighted random walks."""
    node_characteristics: Dict[Any, Dict[Any, float]] = {}
    for node in graph.nodes:
        all_walks = [weighted_random_walk(graph, node, walk_length, weight) for _ in range(num_walks)]
        visit_counts: Dict[Any, int] = defaultdict(int)
        for walk in all_walks:
            for visited_node in walk:
                visit_counts[visited_node] += 1

        total_visits = sum(visit_counts.values()) or 1
        node_characteristics[node] = {n: count / total_visits for n, count in visit_counts.items()}
    return node_characteristics


def localize_root_causes(
    r_dict: Dict[int, np.ndarray],
    labels: List[int],
    changepoint: int,
    var_map: Optional[Dict[int, str]] = None,
    top_k: int = 5,
    thr: float = 0.1,
) -> List[str]:
    """Rank anomalous components/services using differential graph random walks."""
    all_windows = list(r_dict.keys())
    if not all_windows or changepoint >= len(all_windows):
        return []

    normal_idxs = list(range(0, changepoint))
    abnormal_idxs = list(range(changepoint, len(all_windows)))

    if not normal_idxs or not abnormal_idxs:
        return []

    def cluster_centroid(idxs: List[int]) -> np.ndarray:
        M_sum = np.zeros_like(r_dict[all_windows[0]])
        for i in idxs:
            win_key = all_windows[i]
            M_sum += r_dict[win_key]
        return M_sum / len(idxs)

    normal_mat = cluster_centroid(normal_idxs)
    abnormal_mat = cluster_centroid(abnormal_idxs)

    max_norm = np.max(np.abs(normal_mat)) or 1.0
    normal_mat = normal_mat / max_norm
    normal_mat[np.where(np.abs(normal_mat) < thr)] = 0.0

    max_abn = np.max(np.abs(abnormal_mat)) or 1.0
    abnormal_mat = abnormal_mat / max_abn
    abnormal_mat[np.where(np.abs(abnormal_mat) < thr)] = 0.0

    sub_G = np.maximum(0.0, abnormal_mat - normal_mat)
    np.fill_diagonal(sub_G, 0.0)

    G = nx.from_numpy_array(sub_G)
    node_characteristics = characterize_nodes_weighted(G, walk_length=10, num_walks=50, weight="weight")

    total_f: Dict[int, float] = defaultdict(float)
    for _, characteristics in node_characteristics.items():
        for node, freq in characteristics.items():
            total_f[node] += freq

    ranked = sorted(total_f.items(), key=lambda x: x[1], reverse=True)

    result_services = []
    for node_idx, _ in ranked[:top_k]:
        name = var_map.get(node_idx, str(node_idx)) if var_map else str(node_idx)
        result_services.append(name)

    return result_services
