"""
测试 HuggingFace、GitHub Trending、OpenReview 三个新爬虫
"""

import asyncio
import os
import sys
import tempfile
import shutil

sys.path.insert(0, "/home/ubuntu/lrg/arh")

from datetime import datetime, timezone


async def test_huggingface():
    print("=" * 60)
    print("[1/3] HuggingFace Trending Papers 爬虫测试")
    print("=" * 60)

    from arh.crawler.huggingface.crawler import HuggingFaceCrawler

    crawler = HuggingFaceCrawler(config={
        "keywords": [],
        "incremental": True,
        "days_back": 2,      # 只获取最近2天，减少请求量
        "per_day_limit": 10,  # 每天最多10篇
        "max_retries": 2,
        "retry_delay": 5,
    })

    results = await crawler.crawl()

    if results:
        print(f"\n爬取成功: {len(results)} 篇论文")
        for i, r in enumerate(results[:5]):
            print(f"\n  [{i+1}] {r.title}")
            print(f"      URL: {r.url}")
            print(f"      Authors: {r.authors[:3]}{'...' if len(r.authors) > 3 else ''}")
            print(f"      Upvotes: {r.metadata.get('upvotes', 'N/A')}")
            print(f"      Date: {r.metadata.get('date', 'N/A')}")
            print(f"      Abstract: {r.abstract[:100]}...")
    else:
        print("未获取到结果（可能是网络问题或API变更）")

    # 测试持久化
    if results:
        print(f"\n--- 测试 crawl_and_save ---")
        tmpdir = tempfile.mkdtemp()
        db_path = os.path.join(tmpdir, "test_hf.db")
        try:
            from arh.data.database import DatabaseManager
            from arh.data.models import Paper

            db = DatabaseManager({"engine": "sqlite", "sqlite_path": db_path, "wal_mode": True})
            db.create_tables()

            session = db.get_session()
            saved = await crawler.crawl_and_save(session)
            print(f"  新增保存: {saved} 篇")

            # 查询验证
            from sqlalchemy import select
            papers = list(session.execute(select(Paper).where(Paper.source == "huggingface")).scalars().all())
            print(f"  数据库中 HuggingFace 论文: {len(papers)} 篇")
            if papers:
                p = papers[0]
                print(f"  示例: {p.title}")
                print(f"  分类: {p.sub_category}")
                print(f"  额外信息: upvotes={p.extra_info.get('upvotes', 'N/A')}")

            session.close()
            db.close()
        finally:
            shutil.rmtree(tmpdir, ignore_errors=True)

    return len(results)


async def test_github_trending():
    print("\n" + "=" * 60)
    print("[2/3] GitHub Trending 爬虫测试")
    print("=" * 60)

    from arh.crawler.github.crawler import GithubTrendingCrawler

    crawler = GithubTrendingCrawler(config={
        "keywords": [],
        "incremental": True,
        "since": "daily",
        "languages": ["python"],
        "max_retries": 2,
        "retry_delay": 5,
    })

    results = await crawler.crawl()

    if results:
        print(f"\n爬取成功: {len(results)} 个项目")
        for i, r in enumerate(results[:5]):
            print(f"\n  [{i+1}] {r.title}")
            print(f"      URL: {r.url}")
            print(f"      Desc: {r.abstract[:100]}...")
            print(f"      Lang: {r.metadata.get('language', 'N/A')}")
            print(f"      Stars: {r.metadata.get('stars', 'N/A')}")
            print(f"      Stars Today: {r.metadata.get('stars_today', 'N/A')}")
            print(f"      Forks: {r.metadata.get('forks', 'N/A')}")
    else:
        print("未获取到结果（可能是网络问题或页面结构变更）")

    # 测试持久化
    if results:
        print(f"\n--- 测试 crawl_and_save ---")
        tmpdir = tempfile.mkdtemp()
        db_path = os.path.join(tmpdir, "test_gh.db")
        try:
            from arh.data.database import DatabaseManager
            from arh.data.models import Project

            db = DatabaseManager({"engine": "sqlite", "sqlite_path": db_path, "wal_mode": True})
            db.create_tables()

            session = db.get_session()
            saved = await crawler.crawl_and_save(session)
            print(f"  新增保存: {saved} 个")

            from sqlalchemy import select
            projects = list(session.execute(select(Project).where(Project.source == "github_trending")).scalars().all())
            print(f"  数据库中 GitHub Trending 项目: {len(projects)} 个")
            if projects:
                p = projects[0]
                print(f"  示例: {p.name}")
                print(f"  分类: {p.sub_category}")
                print(f"  Stars: {p.stars}")

            session.close()
            db.close()
        finally:
            shutil.rmtree(tmpdir, ignore_errors=True)

    return len(results)


async def test_openreview():
    print("\n" + "=" * 60)
    print("[3/3] OpenReview 会议论文爬虫测试")
    print("=" * 60)

    from arh.crawler.openreview.crawler import OpenReviewCrawler

    # 使用一个会议测试，限制数量
    crawler = OpenReviewCrawler(config={
        "keywords": [],
        "incremental": True,
        "venues": ["ICLR.cc/2025/Conference"],
        "status": "accepted",
        "per_venue_limit": 10,  # 只获取10篇测试
        "max_retries": 2,
        "retry_delay": 5,
    })

    results = await crawler.crawl()

    if results:
        print(f"\n爬取成功: {len(results)} 篇论文")
        for i, r in enumerate(results[:5]):
            print(f"\n  [{i+1}] {r.title}")
            print(f"      URL: {r.url}")
            print(f"      Authors: {r.authors[:3]}{'...' if len(r.authors) > 3 else ''}")
            print(f"      Keywords: {r.keywords[:5]}")
            print(f"      Venue: {r.metadata.get('venue_short', 'N/A')}")
            print(f"      Area: {r.metadata.get('primary_area', 'N/A')}")
            tldr = r.metadata.get('tldr', '')
            if tldr:
                print(f"      TLDR: {tldr[:100]}...")
    else:
        print("未获取到结果（可能是网络问题或API变更）")

    # 测试持久化
    if results:
        print(f"\n--- 测试 crawl_and_save ---")
        tmpdir = tempfile.mkdtemp()
        db_path = os.path.join(tmpdir, "test_or.db")
        try:
            from arh.data.database import DatabaseManager
            from arh.data.models import Paper

            db = DatabaseManager({"engine": "sqlite", "sqlite_path": db_path, "wal_mode": True})
            db.create_tables()

            session = db.get_session()
            saved = await crawler.crawl_and_save(session)
            print(f"  新增保存: {saved} 篇")

            from sqlalchemy import select
            papers = list(session.execute(select(Paper).where(Paper.source == "openreview")).scalars().all())
            print(f"  数据库中 OpenReview 论文: {len(papers)} 篇")
            if papers:
                p = papers[0]
                print(f"  示例: {p.title}")
                print(f"  分类: {p.sub_category}")

            session.close()
            db.close()
        finally:
            shutil.rmtree(tmpdir, ignore_errors=True)

    return len(results)


async def main():
    print("ARH 新爬虫测试")
    print("=" * 60)

    hf_count = await test_huggingface()
    gh_count = await test_github_trending()
    or_count = await test_openreview()

    print("\n" + "=" * 60)
    print("测试汇总:")
    print(f"  HuggingFace:    {hf_count} 篇论文")
    print(f"  GitHub Trending: {gh_count} 个项目")
    print(f"  OpenReview:     {or_count} 篇论文")
    total = hf_count + gh_count + or_count
    print(f"  总计: {total} 条")
    print("=" * 60)


if __name__ == "__main__":
    asyncio.run(main())
