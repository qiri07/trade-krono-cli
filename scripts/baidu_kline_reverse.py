#!/usr/bin/env python3
"""
百度财经 K 线 API 逆向工程脚本
使用 Playwright 拦截网络请求，自动发现并提取 K 线数据 API

核心思路：
1. 访问股票详情页触发前端请求
2. 拦截所有网络响应，识别 K 线/历史数据 API
3. 自动提取 API URL、参数、返回结构
4. 直接调用 API 获取结构化数据
"""

from __future__ import annotations

import asyncio
import json
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

from loguru import logger
from playwright.async_api import Response, async_playwright


class BaiduKlineReverseEngineer:
    """百度财经 K 线 API 逆向工程器"""

    def __init__(self, headless: bool = True, timeout: int = 30000):
        self.headless = headless
        self.timeout = timeout
        self.discovered_apis: list[dict] = []
        self.kline_data: dict = {}

    def _is_kline_response(self, url: str, content_type: str = "") -> bool:
        """判断是否为 K 线/历史数据 API"""
        url_lower = url.lower()
        keywords = [
            "kline", "history", "his", "daily", "day",
            "quote", "quote/history", "quote/kline",
            "chart", "line", "candle"
        ]
        return any(kw in url_lower for kw in keywords)

    def _is_financial_response(self, url: str) -> bool:
        """判断是否为财务/估值 API"""
        url_lower = url.lower()
        keywords = [
            "financial", "report", "balance", "income", "cashflow",
            "valuation", "pe", "pb", "roe", "eps",
            "f10", "report", "basic"
        ]
        return any(kw in url_lower for kw in keywords)

    def _is_reference_response(self, url: str) -> bool:
        """判断是否为参考数据 API"""
        url_lower = url.lower()
        keywords = [
            "reference", "ref", "basic", "info",
            "company", "profile", "industry", "concept"
        ]
        return any(kw in url_lower for kw in keywords)

    async def _on_response(self, response: Response) -> None:
        """拦截响应回调"""
        try:
            url = response.url
            content_type = response.headers.get("content-type", "")

            # 只处理 JSON 响应
            if "application/json" not in content_type and "text/json" not in content_type:
                return

            # 尝试解析 JSON
            try:
                data = await response.json()
            except Exception:
                return

            # 分类记录
            api_info = {
                "url": url,
                "method": response.request.method,
                "status": response.status,
                "content_type": content_type,
                "params": parse_qs(urlparse(url).query),
                "timestamp": datetime.now().isoformat(),
                "sample_keys": list(data.keys()) if isinstance(data, dict) else [],
                "data_type": "unknown"
            }

            if self._is_kline_response(url):
                api_info["data_type"] = "kline"
                self.discovered_apis.append(api_info)
                logger.info(f"🎯 发现 K 线 API: {url}")
            elif self._is_financial_response(url):
                api_info["data_type"] = "financial"
                self.discovered_apis.append(api_info)
                logger.info(f"📊 发现财务 API: {url}")
            elif self._is_reference_response(url):
                api_info["data_type"] = "reference"
                self.discovered_apis.append(api_info)
                logger.info(f"📋 发现参考数据 API: {url}")

        except Exception as e:
            logger.debug(f"响应处理失败: {e}")

    async def discover_apis(self, symbols: list[str]) -> dict[str, Any]:
        """发现指定股票的所有相关 API"""
        logger.info(f"开始逆向分析 {len(symbols)} 只股票的 API...")

        async with async_playwright() as p:
            # 使用已安装的 chromium 路径
            executable_path = "/home/onai/.cache/ms-playwright/chromium-1234/chrome-linux64/chrome"
            browser = await p.chromium.launch(
                headless=True,
                executable_path=executable_path,
                args=[
                    "--disable-blink-features=AutomationControlled",
                    "--disable-web-security",
                    "--disable-dev-shm-usage",
                    "--no-sandbox",
                    "--disable-gpu"
                ]
            )
            context = await browser.new_context(
                viewport={"width": 1920, "height": 1080},
                user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"
            )
            page = await context.new_page()

            # 注册响应拦截
            page.on("response", self._on_response)

            # 为每个股票访问详情页
            for symbol in symbols:
                logger.info(f"📈 访问股票: {symbol}")
                try:
                    await page.goto(f"https://finance.baidu.com/quote/{symbol}/",
                                   wait_until="networkidle", timeout=self.timeout)
                    await page.wait_for_load_state("networkidle", timeout=10000)
                    await page.wait_for_timeout(3000)  # 等待异步请求完成
                except Exception as e:
                    logger.warning(f"访问 {symbol} 失败: {e}")

            await browser.close()

        return {
            "total_apis": len(self.discovered_apis),
            "kline_apis": [a for a in self.discovered_apis if a["data_type"] == "kline"],
            "financial_apis": [a for a in self.discovered_apis if a["data_type"] == "financial"],
            "reference_apis": [a for a in self.discovered_apis if a["data_type"] == "reference"],
            "all_apis": self.discovered_apis
        }

    async def fetch_kline_data(self, symbol: str, api_info: dict) -> dict:
        """直接调用已发现的 K 线 API 获取数据"""
        params = {k: v[0] if isinstance(v, list) else v
                  for k, v in api_info["params"].items()}

        async with async_playwright() as p:
            browser = await p.chromium.launch(headless=True)
            context = await browser.new_context()

            try:
                response = await context.request.get(
                    api_info["url"],
                    params=params,
                    headers={
                        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
                        "Referer": f"https://finance.baidu.com/quote/{symbol}/",
                        "Accept": "application/json, text/plain, */*",
                    }
                )
                if response.ok:
                    data = await response.json()
                    return {"success": True, "data": data, "url": response.url}
                else:
                    return {"success": False, "error": f"HTTP {response.status}"}
            except Exception as e:
                return {"success": False, "error": str(e)}
            finally:
                if context.browser is not None:
                    await context.browser.close()

    def save_report(self, output_path: str) -> None:
        """保存逆向分析报告"""
        report = {
            "timestamp": datetime.now().isoformat(),
            "summary": {
                "total_apis": len(self.discovered_apis),
                "kline_count": len([a for a in self.discovered_apis if a["data_type"] == "kline"]),
                "financial_count": len([a for a in self.discovered_apis if a["data_type"] == "financial"]),
                "reference_count": len([a for a in self.discovered_apis if a["data_type"] == "reference"]),
            },
            "apis": self.discovered_apis
        }
        Path(output_path).write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        logger.info(f"📄 报告已保存: {output_path}")


async def main():
    """主函数"""
    # 目标股票（可扩展）
    symbols = ["sh600518", "sh600519", "sz000858", "sh601318", "sz000001"]

    engineer = BaiduKlineReverseEngineer(headless=True, timeout=30000)

    # 1. 发现 API
    logger.info("=" * 60)
    logger.info("🚀 启动百度财经 K 线 API 逆向分析")
    logger.info("=" * 60)

    result = await engineer.discover_apis(symbols)

    # 2. 输出结果
    logger.info("=" * 60)
    logger.info("📊 逆向分析结果汇总")
    logger.info("=" * 60)
    logger.info(f"总发现 API: {result['total_apis']}")
    logger.info(f"K 线 API: {len(result['kline_apis'])}")
    logger.info(f"财务 API: {len(result['financial_apis'])}")
    logger.info(f"参考数据 API: {len(result['reference_apis'])}")

    # 详细输出 K 线 API
    if result["kline_apis"]:
        logger.info("\n🎯 K 线 API 详情:")
        for api in result["kline_apis"]:
            logger.info(f"  URL: {api['url']}")
            logger.info(f"  参数: {api['params']}")
            logger.info(f"  样例字段: {api['sample_keys'][:10]}")

    # 详细输出财务 API
    if result["financial_apis"]:
        logger.info("\n📊 财务 API 详情:")
        for api in result["financial_apis"]:
            logger.info(f"  URL: {api['url']}")
            logger.info(f"  参数: {api['params']}")

    # 保存报告
    output_path = f"outputs/results/baidu_api_reverse_{datetime.now().strftime('%Y%m%d_%H%M%S')}.json"
    Path(output_path).parent.mkdir(parents=True, exist_ok=True)

    Path(output_path).write_text(
        json.dumps({"timestamp": datetime.now().isoformat(), "apis": engineer.discovered_apis},
                   ensure_ascii=False, indent=2),
        encoding="utf-8"
    )
    logger.info(f"📄 详细报告已保存: {output_path}")

    # 如果有 K 线 API，尝试直接获取数据
    if engineer.discovered_apis:
        kline_apis = [a for a in engineer.discovered_apis if a["data_type"] == "kline"]
        if kline_apis:
            logger.info("\n🔍 尝试直接调用 K 线 API 获取数据...")
            for api in kline_apis[:3]:  # 只测试前 3 个
                logger.info(f"测试 API: {api['url']}")
                # 这里可以添加直接调用逻辑


if __name__ == "__main__":
    asyncio.run(main())
