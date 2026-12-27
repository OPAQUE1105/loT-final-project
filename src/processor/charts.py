"""绘制处理模块返回的查询结果。仅在 Tk 主线程调用。"""
from datetime import datetime

from matplotlib import dates, font_manager, rcParams

from src.processor.processing import UNITS
from src.shared.desktop import COLORS, NAMES

available = {font.name for font in font_manager.fontManager.ttflist}
for family in ("Microsoft YaHei", "PingFang SC", "Heiti SC", "SimHei", "Noto Sans CJK SC", "Songti SC"):
    if family in available:
        rcParams["font.family"] = [family, "DejaVu Sans"]
        break
rcParams["axes.unicode_minus"] = False


def correlation_label(r):
    if r == 0:
        return "无线性相关"
    strength = "强" if abs(r) >= 0.7 else "中等" if abs(r) >= 0.4 else "弱"
    return strength + ("正相关" if r > 0 else "负相关")


def render(ax, mode, sensor, result):
    ax.clear()
    if mode == "history":
        points = result
        if not points:
            return "该时间范围内暂无数据"
    else:
        if result["status"] != "ok":
            return result["message"]
        points = result["points"]

    ax.spines[["top", "right"]].set_visible(False)
    ax.grid(alpha=0.18)
    ax.set_axisbelow(True)
    if mode == "correlation":
        ax.scatter([p["temperature"] for p in points], [p["humidity"] for p in points],
                   s=20, alpha=0.55, color=COLORS["humidity"], label="同一时刻的温湿度")
        ax.set(xlabel="温度 (℃)", ylabel="湿度 (%RH)")
        r = result["coefficient"]
        summary = f'配对样本 {result["sample_count"]} 组    Pearson r = {r:.4f}    {correlation_label(r)}'
    else:
        times = [datetime.fromisoformat(p["timestamp"]) for p in points]
        locator = dates.AutoDateLocator(minticks=3, maxticks=7)
        ax.xaxis.set_major_locator(locator)
        ax.xaxis.set_major_formatter(dates.DateFormatter("%m-%d\n%H:%M"))
        if len(times) == 1:
            center = dates.date2num(times[0])
            ax.set_xlim(center - 1/24, center + 1/24)
        marker = "o" if len(times) < 50 else None
        ax.set(xlabel="测量时间", ylabel=f"{NAMES[sensor]} ({UNITS[sensor]})")
        if mode == "history":
            values = [p["value"] for p in points]
            ax.plot(times, values, color=COLORS[sensor], label=NAMES[sensor], marker=marker)
            summary = (f"共 {len(values)} 条    最低 {min(values)} {UNITS[sensor]}    "
                       f"最高 {max(values)} {UNITS[sensor]}")
        else:
            ax.plot(times, [p["actual"] for p in points], color="#245998", linewidth=1.8, label="历史实测", marker=marker)
            ax.plot(times, [p["predicted"] for p in points], "--", color="#bf542d",
                    label="预测温度（回测）", marker=marker, linewidth=1.3)
            ax.fill_between(times, [p["actual"] for p in points],
                            [p["predicted"] for p in points], color="#E79A46", alpha=0.17)
            r2 = "无定义" if result["r2"] is None else f'{result["r2"]:.3f}'
            summary = (f'{result["method_label"]}    MAE {result["mae"]:.3f} ℃    '
                       f'RMSE {result["rmse"]:.3f} ℃    R² {r2}    '
                       f'有效 {result["valid_points"]} 点    缺少参考值 {result["missing_reference"]} 点')
    ax.legend(loc="upper right")
    return summary
