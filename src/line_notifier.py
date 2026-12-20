"""LINE Messaging API Flex Message 合併推播模組（節省每月 200 則免費額度）。"""

from __future__ import annotations

from typing import Any

import requests

from src.models import AlertDecision, GlobalSettings, RouteScanResult

LINE_PUSH_ENDPOINT = "https://api.line.me/v2/bot/message/push"
MAX_CAROUSEL_BUBBLES = 10  # LINE Flex Carousel 上限為 12 張，保留安全上限 10 張


def _format_money(currency: str, amount: int) -> str:
    prefix = "NT$" if currency == "TWD" else f"{currency} "
    return f"{prefix}{amount:,}"


def build_route_bubble(
    result: RouteScanResult,
    decision: AlertDecision,
    settings: GlobalSettings,
) -> dict[str, Any]:
    """將單一達標航線組裝成精美的 LINE Flex Message Bubble 卡片。"""
    route = result.route
    cheapest = result.offers[0]
    currency = settings.currency

    diff = route.target_price - cheapest.price
    badge_text = (
        f"低於目標省 {_format_money(currency, diff)}"
        if diff >= 0
        else "創下歷史新低"
    )
    mode_tag = (
        f"彈性月掃描 {route.month}（{route.trip_days} 天）"
        if route.mode == "flexible_month"
        else f"固定日期 {cheapest.date_label}"
    )

    body_contents: list[dict[str, Any]] = [
        {
            "type": "box",
            "layout": "baseline",
            "spacing": "sm",
            "contents": [
                {
                    "type": "text",
                    "text": _format_money(currency, cheapest.price),
                    "weight": "bold",
                    "size": "xxl",
                    "color": "#0F766E",
                    "flex": 0,
                },
                {
                    "type": "text",
                    "text": f"目標 {_format_money(currency, route.target_price)}",
                    "size": "xs",
                    "color": "#64748B",
                    "flex": 0,
                },
            ],
        },
        {
            "type": "box",
            "layout": "horizontal",
            "margin": "sm",
            "contents": [
                {
                    "type": "text",
                    "text": f"🔥 {badge_text}",
                    "size": "xs",
                    "weight": "bold",
                    "color": "#B91C1C",
                    "flex": 0,
                }
            ],
        },
        {
            "type": "text",
            "text": f"🔔 {decision.reason}",
            "size": "xs",
            "color": "#475569",
            "wrap": True,
            "margin": "sm",
        },
    ]

    # 歷史最低價與歷史平均比較
    stats_parts: list[str] = []
    if decision.previous_lowest_price is not None:
        stats_parts.append(
            f"歷史最低 {_format_money(currency, decision.previous_lowest_price)}"
        )
    if decision.average_price is not None:
        avg_diff = decision.average_price - cheapest.price
        if avg_diff > 0:
            stats_parts.append(f"比均價省 {_format_money(currency, avg_diff)}")
        else:
            stats_parts.append(
                f"歷史均價 {_format_money(currency, decision.average_price)}"
            )
    if result.price_insights and result.price_insights.level_zh:
        stats_parts.append(f"Google 評估：{result.price_insights.level_zh}")

    if stats_parts:
        body_contents.append(
            {
                "type": "text",
                "text": "📊 " + "｜".join(stats_parts),
                "size": "xs",
                "color": "#334155",
                "wrap": True,
                "margin": "sm",
            }
        )

    body_contents.append({"type": "separator", "margin": "md"})
    body_contents.append(
        {
            "type": "text",
            "text": "推薦最便宜組合 Top " + str(min(len(result.offers), settings.max_results_per_route)),
            "weight": "bold",
            "size": "xs",
            "color": "#0F172A",
            "margin": "md",
        }
    )

    has_lcc = False
    for idx, offer in enumerate(result.offers[: settings.max_results_per_route], start=1):
        if offer.is_lcc:
            has_lcc = True
        lcc_tag = " [廉航]" if offer.is_lcc else ""
        time_part = (
            f"{offer.departure_time}→{offer.arrival_time}"
            if offer.departure_time and offer.arrival_time
            else offer.duration_text
        )
        body_contents.append(
            {
                "type": "box",
                "layout": "vertical",
                "margin": "sm",
                "paddingAll": "sm",
                "backgroundColor": "#F8FAFC",
                "cornerRadius": "md",
                "contents": [
                    {
                        "type": "box",
                        "layout": "horizontal",
                        "contents": [
                            {
                                "type": "text",
                                "text": f"{idx}. {offer.date_label}",
                                "size": "xs",
                                "weight": "bold",
                                "color": "#1E293B",
                                "flex": 3,
                            },
                            {
                                "type": "text",
                                "text": _format_money(currency, offer.price),
                                "size": "sm",
                                "weight": "bold",
                                "color": "#0F766E",
                                "align": "end",
                                "flex": 2,
                            },
                        ],
                    },
                    {
                        "type": "text",
                        "text": f"{offer.airline}{lcc_tag}｜{offer.stops_label}｜{time_part}",
                        "size": "xxs",
                        "color": "#475569",
                        "wrap": True,
                        "margin": "xs",
                    },
                ],
            }
        )

    if has_lcc:
        body_contents.append(
            {
                "type": "text",
                "text": "※ 廉價航空票價通常不含託運行李，購票前請留意行李加購費用。",
                "size": "xxs",
                "color": "#94A3B8",
                "wrap": True,
                "margin": "md",
            }
        )

    return {
        "type": "bubble",
        "size": "mega",
        "header": {
            "type": "box",
            "layout": "vertical",
            "backgroundColor": "#0F172A",
            "paddingAll": "lg",
            "contents": [
                {
                    "type": "text",
                    "text": f"✈️ 便宜機票快訊｜{route.departure_id} → {route.arrival_id}",
                    "color": "#38BDF8",
                    "size": "xs",
                    "weight": "bold",
                },
                {
                    "type": "text",
                    "text": route.name,
                    "color": "#FFFFFF",
                    "size": "md",
                    "weight": "bold",
                    "wrap": True,
                    "margin": "xs",
                },
                {
                    "type": "text",
                    "text": f"{mode_tag}｜來源：{result.provider_used}",
                    "color": "#CBD5E1",
                    "size": "xxs",
                    "margin": "xs",
                },
            ],
        },
        "body": {
            "type": "box",
            "layout": "vertical",
            "contents": body_contents,
        },
        "footer": {
            "type": "box",
            "layout": "vertical",
            "spacing": "sm",
            "contents": [
                {
                    "type": "button",
                    "style": "primary",
                    "color": "#0F766E",
                    "height": "sm",
                    "action": {
                        "type": "uri",
                        "label": "🔎 前往 Google Flights 查票",
                        "uri": cheapest.booking_url,
                    },
                }
            ],
        },
    }


def build_combined_flex_message(
    alerts: list[tuple[RouteScanResult, AlertDecision]],
    settings: GlobalSettings,
) -> dict[str, Any]:
    """將多條達標航線合併為單一則 LINE Flex Message（大幅節省免費額度）。"""
    bubbles = [
        build_route_bubble(res, dec, settings)
        for res, dec in alerts[:MAX_CAROUSEL_BUBBLES]
    ]
    cheapest_overall = min(res.offers[0].price for res, _ in alerts)
    first_name = alerts[0][0].route.name
    if len(alerts) == 1:
        alt_text = (
            f"✈️ 便宜機票快訊：{first_name} 最低 "
            f"{_format_money(settings.currency, cheapest_overall)}"
        )
        contents: dict[str, Any] = bubbles[0]
    else:
        alt_text = (
            f"✈️ 發現 {len(alerts)} 條便宜機票特價！最低 "
            f"{_format_money(settings.currency, cheapest_overall)} 起"
        )
        contents = {
            "type": "carousel",
            "contents": bubbles,
        }

    return {
        "type": "flex",
        "altText": alt_text[:400],
        "contents": contents,
    }


def format_plain_summary(
    alerts: list[tuple[RouteScanResult, AlertDecision]],
    settings: GlobalSettings,
) -> str:
    """供終端機 --dry-run 模式印出的可讀摘要。"""
    lines: list[str] = [
        f"===== LINE 合併推播預覽（共 {len(alerts)} 條達標航線，僅消耗 1 則推播額度）====="
    ]
    for res, dec in alerts:
        c = res.offers[0]
        lines.append(
            f"\n✈️ {res.route.name}（{res.route.departure_id} → {res.route.arrival_id}｜來源：{res.provider_used}）"
        )
        lines.append(
            f"   最低價：{_format_money(settings.currency, c.price)}（目標 {_format_money(settings.currency, res.route.target_price)}）｜{dec.reason}"
        )
        for idx, offer in enumerate(res.offers[: settings.max_results_per_route], start=1):
            lcc = " [廉航]" if offer.is_lcc else ""
            lines.append(
                f"   {idx}. {offer.date_label}｜{_format_money(settings.currency, offer.price)}｜{offer.airline}{lcc}｜{offer.stops_label}"
            )
        lines.append(f"   查票連結：{c.booking_url}")
    return "\n".join(lines)


class LineNotifier:
    """透過 LINE Messaging API Push 端點發送 Flex Message 卡片。"""

    def __init__(
        self,
        channel_access_token: str,
        target_ids: tuple[str, ...],
        *,
        timeout: int = 20,
        session: requests.Session | None = None,
    ) -> None:
        self.token = channel_access_token
        self.target_ids = target_ids
        self.timeout = timeout
        self.session = session or requests.Session()

    def _push(self, target_id: str, messages: list[dict[str, Any]]) -> None:
        resp = self.session.post(
            LINE_PUSH_ENDPOINT,
            headers={
                "Authorization": f"Bearer {self.token}",
                "Content-Type": "application/json",
            },
            json={"to": target_id, "messages": messages},
            timeout=self.timeout,
        )
        if not resp.ok:
            raise RuntimeError(
                f"LINE Push 失敗（HTTP {resp.status_code}）：{resp.text}"
            )

    def send_alerts(
        self,
        alerts: list[tuple[RouteScanResult, AlertDecision]],
        settings: GlobalSettings,
    ) -> int:
        """將全部達標航線合併為 1 則 Flex 輪播卡片推播給所有設定對象，回傳消耗推播則數。"""
        if not alerts:
            return 0
        flex_msg = build_combined_flex_message(alerts, settings)
        sent = 0
        for target_id in self.target_ids:
            self._push(target_id, [flex_msg])
            sent += 1
        return sent

    def send_test_card(self) -> int:
        """發送一則精美的 LINE Flex 測試卡片驗證設定是否成功。"""
        test_flex = {
            "type": "flex",
            "altText": "✅ 便宜機票監測機器人連線測試成功！",
            "contents": {
                "type": "bubble",
                "header": {
                    "type": "box",
                    "layout": "vertical",
                    "backgroundColor": "#0F766E",
                    "paddingAll": "lg",
                    "contents": [
                        {
                            "type": "text",
                            "text": "✅ LINE 推播測試成功",
                            "color": "#FFFFFF",
                            "weight": "bold",
                            "size": "md",
                        }
                    ],
                },
                "body": {
                    "type": "box",
                    "layout": "vertical",
                    "contents": [
                        {
                            "type": "text",
                            "text": "你的便宜機票監測雷達已連線完成！之後只要掃描到低於目標價的機票，系統就會自動合併推播精美卡片給你 ✈️",
                            "wrap": True,
                            "size": "sm",
                            "color": "#334155",
                        }
                    ],
                },
            },
        }
        sent = 0
        for target_id in self.target_ids:
            self._push(target_id, [test_flex])
            sent += 1
        return sent
