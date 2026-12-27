"""按时间交集计算三组历史 Pearson 相关系数。"""
from itertools import combinations
from statistics import correlation, StatisticsError

from src.shared.protocol import SENSOR_TYPES


def pairwise_correlations(series):
    indexed = {sensor: {row["timestamp"]: row["value"] for row in series[sensor]}
               for sensor in SENSOR_TYPES}
    result = {}
    for a, b in combinations(SENSOR_TYPES, 2):
        x, y = indexed[a], indexed[b]
        stamps = [t for t in x if t in y]
        coefficient = None
        if len(stamps) >= 2:
            try:
                coefficient = correlation([x[t] for t in stamps], [y[t] for t in stamps])
            except StatisticsError:
                # 任意一列为常数时，相关系数无定义。
                pass
        result[a, b] = coefficient, len(stamps)
    return result
