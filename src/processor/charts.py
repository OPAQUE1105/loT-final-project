"""绘制处理模块返回的查询结果。仅在 Tk 主线程调用。"""
from datetime import datetime
from math import nan

from src.processor.processing.periods import PERIODS, advance

from matplotlib import dates, font_manager, rcParams

from src.processor.processing import UNITS
from src.shared.desktop import COLORS, NAMES

available = {font.name for font in font_manager.fontManager.ttflist}
for family in ("Microsoft YaHei", "PingFang SC", "Heiti SC", "SimHei", "Noto Sans CJK SC", "Songti SC"):
    if family in available:
        rcParams["font.family"] = [family, "DejaVu Sans"]
        break
rcParams["axes.unicode_minus"] = False


def render(ax, mode, sensor, result, unit=None):
    ax.clear()
    ax.set_axis_on()
    if mode == "correlation":
        return render_correlations(ax, result, unit)
    if mode == "history":
        points = result
        if not points:
            return "该时间范围内暂无数据"
    else:
        if result["status"] != "ok" and not (unit and result["points"]):
            return result["message"]
        points = result["points"]

    ax.spines[["top", "right"]].set_visible(False)
    ax.grid(alpha=0.18)
    ax.set_axisbelow(True)
    times = [datetime.fromisoformat(p["timestamp"]) for p in points]
    if unit:
        ticks = times.copy()
        if mode == "forecast":
            ticks.append(datetime.fromisoformat(result["forward"]["timestamp"]))
        if len(ticks) > 7:
            ticks = [ticks[round(i * (len(ticks) - 1) / 6)] for i in range(7)]
        ax.set_xticks(ticks)
        fmt = {"hour": "%m-%d\n%H:%M", "day": "%m-%d", "month": "%Y-%m"}
        ax.xaxis.set_major_formatter(dates.DateFormatter(fmt[unit]))
        if len(ticks) == 1:
            ax.set_xlim(advance(times[0], unit, -1), advance(times[0], unit))
    else:
        locator = dates.AutoDateLocator(minticks=3, maxticks=7)
        ax.xaxis.set_major_locator(locator)
        ax.xaxis.set_major_formatter(dates.DateFormatter("%m-%d\n%H:%M"))
        if len(times) == 1:
            center = dates.date2num(times[0])
            ax.set_xlim(center - 1/24, center + 1/24)
    marker = "o" if len(times) < 50 else None
    ax.set(xlabel=f"测量时间（按{PERIODS[unit]}取均值）" if unit else "测量时间", ylabel=f"{NAMES[sensor]} ({UNITS[sensor]})")
    if mode == "history":
        values = [p["value"] for p in points]
        ax.plot(times, values, color=COLORS[sensor], label=NAMES[sensor], marker=marker)
        summary = (f"共 {len(values)} 条    最低 {min(values):.2f} {UNITS[sensor]}    "
                   f"最高 {max(values):.2f} {UNITS[sensor]}")
    else:
        predictions = [p["predicted"] if p["predicted"] is not None else nan for p in points]
        if unit:
            forward = result["forward"]
            ax.scatter([datetime.fromisoformat(forward["timestamp"])], [forward["predicted"]],
                       zorder=5, s=55, marker="D", color="#bf542d", label="下一期预测")
        ax.plot(times, [p["actual"] for p in points], color="#245998", linewidth=1.8, label="历史实测", marker=marker)
        ax.plot(times, predictions, "--", color="#bf542d",
                label=f"预测{NAMES[sensor]}（回测）", marker=marker, linewidth=1.3)
        ax.fill_between(times, [p["actual"] for p in points],
                        predictions, color="#E79A46", alpha=0.17)
        if not result["valid_points"]:
            ax.legend(loc="upper right")
            return result["message"]
        r2 = "无定义" if result["r2"] is None else f'{result["r2"]:.3f}'
        summary = (f'{result["method_label"]}    MAE {result["mae"]:.3f} {UNITS[sensor]}    '
                   f'RMSE {result["rmse"]:.3f} {UNITS[sensor]}    R² {r2}    '
                   f'有效 {result["valid_points"]} 点    缺少参考值 {result["missing_reference"]} 点')
    ax.legend(loc="upper right")
    return summary


def render_correlations(ax, results, unit):
    """用同一条 -1 到 1 的刻度比较各组相关方向和强度。"""
    ax.spines[:].set_visible(False)
    ax.set_axisbelow(True)
    ax.grid(axis="x", alpha=0.18)
    ax.axvline(0, color="#92A5B9", linewidth=1)
    labels = []
    for i, ((a, b), (r, count)) in enumerate(results.items()):
        labels.append(f"{NAMES[a]} 与 {NAMES[b]}\nn = {count}")
        if r is None:
            text = "样本不足" if count < 2 else "无变化，相关系数未定义"
            ax.text(0, i, text, color="#566E85", ha="center", va="center", backgroundcolor="white")
            continue
        color = "#255C99" if r >= 0 else "#BF542D"
        ax.barh(i, r, height=0.38, color=color)
        # 空间不足时将数字移到条形内侧。
        inside = abs(r) > 0.75
        right = (r >= 0) != inside
        ax.text(r + (0.035 if right else -0.035), i, f"{r:.3f}",
                color="white" if inside else color, weight="bold",
                ha="left" if right else "right", va="center")
    ax.set_yticks(range(len(labels)), labels)
    ax.set_ylim(len(labels) - 0.45, -0.55)
    ax.set_xticks([-1, -0.5, 0, 0.5, 1])
    ax.set_xlim(-1.03, 1.03)
    ax.tick_params(length=0, pad=9)
    ax.set_xlabel("负相关  ←     Pearson r     →  正相关", labelpad=10)
    basis = f"按{PERIODS[unit]}均值配对" if unit else "按测量时间精确配对"
    return f"{basis}    n 为各组有效配对数，缺失值不补零"
