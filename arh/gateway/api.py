"""
FastAPI Web 服务集成

将 FastAPI 集成to gateway 层，with IM 通道共存于同一process，
提供 RESTful API 端点供外部calland Web 端管理。
"""

from typing import Any, Dict, List, Optional

from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import RedirectResponse
from pydantic import BaseModel as APIModel

from arh.core.logger import get_logger

logger = get_logger(__name__)


# ---- request/response模型 ----

class SearchRequest(APIModel):
    query: str
    field: str = ""
    limit: int = 10


class TopicRequest(APIModel):
    topic: str
    generate_report: bool = False


class PaperAnalyzeRequest(APIModel):
    url: str
    title: str = ""
    abstract: str = ""


class ChatRequest(APIModel):
    message: str
    user_id: str = "api_user"
    channel: str = "api"


class ConfigUpdateRequest(APIModel):
    keywords: Optional[List[str]] = None
    focus_areas: Optional[List[str]] = None


class ConversationCreateRequest(APIModel):
    session_id: str
    title: str = ""
    platform_id: str = ""


class ConversationSwitchRequest(APIModel):
    session_id: str
    conversation_id: str


class PersonaCreateRequest(APIModel):
    id: str
    name: str
    system_prompt: str
    description: str = ""


class PersonaUpdateRequest(APIModel):
    name: Optional[str] = None
    system_prompt: Optional[str] = None
    description: Optional[str] = None


# ---- FastAPI 应用 ----

def create_app() -> FastAPI:
    """create FastAPI 应用instance"""
    app = FastAPI(
        title="ARH - AI Research Helper",
        description="AI 科研助手 API 服务",
        version="0.1.0-alpha",
    )

    # CORS 中间件
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    # 注册路由
    _register_routes(app)

    return app


def _register_routes(app: FastAPI) -> None:
    """注册 API 路由"""

    @app.get("/")
    async def root():
        """根path重定向to API 文档"""
        return RedirectResponse(url="/docs")

    @app.get("/api/health")
    async def health_check():
        """健康check"""
        return {"status": "ok", "service": "ARH"}

    @app.post("/api/search")
    async def search_papers(req: SearchRequest):
        """search论文"""
        from arh.research.recommender import recommender
        papers = await recommender.recommend_papers(
            query=req.query, field=req.field, limit=req.limit
        )
        return {"query": req.query, "results": papers}

    @app.post("/api/recommend")
    async def recommend_papers(
        field: str = Query(""),
        limit: int = Query(5),
    ):
        """推荐论文"""
        from arh.research.recommender import recommender
        papers = await recommender.recommend_papers(field=field, limit=limit)
        return {"field": field, "results": papers}

    @app.post("/api/recommend/models")
    async def recommend_models(
        task: str = Query(""),
        limit: int = Query(5),
    ):
        """推荐开源模型"""
        from arh.research.recommender import recommender
        models = await recommender.recommend_models(task=task, limit=limit)
        return {"task": task, "results": models}

    @app.post("/api/analyze")
    async def analyze_paper(req: PaperAnalyzeRequest):
        """parse论文"""
        from arh.research.analyzer import paper_analyzer
        result = await paper_analyzer.analyze(
            paper_url=req.url, title=req.title, abstract=req.abstract
        )
        return {"url": req.url, "analysis": result}

    @app.post("/api/topic")
    async def topic_research(req: TopicRequest):
        """选题调研"""
        from arh.research.advisor import topic_advisor
        if req.generate_report:
            result = await topic_advisor.generate_report(req.topic)
        else:
            result = await topic_advisor.suggest(req.topic)
        return {"topic": req.topic, "result": result}

    @app.post("/api/trend")
    async def trend_analysis(field: str = Query(...)):
        """趋势分析"""
        from arh.research.tracker import trend_tracker
        result = await trend_tracker.analyze_trend(field)
        return {"field": field, "analysis": result}

    @app.post("/api/chat")
    async def chat(req: ChatRequest):
        """通用对话"""
        from arh.interaction.nlu import get_nlu, Intent

        nlu = get_nlu()
        parsed = nlu.parse(req.message)

        # search论文意图
        if parsed.intent == Intent.SEARCH_PAPER:
            query = parsed.params.get("query", "")
            if query:
                from arh.research.recommender import recommender
                results = await recommender.recommend_papers(query=query)
                if results:
                    reply_parts = [f"search结果（共 {len(results)} 篇）："]
                    for i, r in enumerate(results, 1):
                        title = r.get("title", "无title")
                        url = r.get("url", "")
                        authors = r.get("authors", [])
                        published = r.get("published", "")
                        abstract = r.get("abstract", "")
                        source = r.get("source", "")
                        reply_parts.append(f"\n{i}. {title}")
                        if authors:
                            author_str = ", ".join(authors[:3])
                            if len(authors) > 3:
                                author_str += " 等"
                            reply_parts.append(f"   author: {author_str}")
                        if published:
                            reply_parts.append(f"   发布: {published[:10]}")
                        if url:
                            reply_parts.append(f"   链接: {url}")
                        if abstract:
                            short_abstract = abstract[:200] + "..." if len(abstract) > 200 else abstract
                            reply_parts.append(f"   摘要: {short_abstract}")
                        if source == "arxiv_live":
                            reply_parts.append("   [实时search结果]")
                    return {"reply": "\n".join(reply_parts)}
                else:
                    return {"reply": "未找to相关论文。建议尝试更具体's关key词，如英文术语。"}
            return {"reply": "请提供search关key词。"}

        # 简单对话走 LLM
        if parsed.intent == Intent.CHAT:
            try:
                from arh.interaction.context import context_manager
                from arh.llm.prompt import PromptTemplates
                from arh.llm.registry import llm_registry
                from arh.core.config import get_config

                config = get_config()
                provider_cls = llm_registry.get(config.llm.provider)
                if provider_cls:
                    provider = provider_cls(config.llm.model_dump())
                    ctx = context_manager.get_or_create(
                        req.user_id, f"api:{req.user_id}", "api"
                    )
                    ctx.add_message("user", req.message)
                    messages = [{"role": "system", "content": PromptTemplates.SYSTEM_PROMPT}]
                    messages.extend(ctx.get_messages(max_turns=5))
                    response = await provider.chat(messages)
                    ctx.add_message("assistant", response.content)
                    return {"reply": response.content}
            except Exception as e:
                logger.error(f"API 对话failed: {e}")
                return {"reply": "对话服务暂not可用，请config LLM。"}

        # 非对话意图return提示
        return {
            "reply": f"识别to意图: {parsed.intent.value}，请使用对应's API 端点get更详细's结果。"
        }

    @app.get("/api/crawl")
    async def trigger_crawl(platform: str = Query("", description="指定平台，None则全部")):
        """触发爬取task"""
        from arh.crawler.scheduler import crawl_scheduler
        if platform:
            results = await crawl_scheduler.crawl_one(platform)
            return {"platform": platform, "count": len(results)}
        else:
            all_results = await crawl_scheduler.crawl_all()
            total = sum(len(v) for v in all_results.values())
            return {"platforms": {k: len(v) for k, v in all_results.items()}, "total": total}

    @app.get("/api/config")
    async def get_current_config():
        """getwhen前config（hide敏感info）"""
        from arh.core.config import get_config
        config = get_config()
        safe_config = config.model_dump()
        # hide API key
        if safe_config.get("llm", {}).get("api_key"):
            safe_config["llm"]["api_key"] = "***"
        return safe_config

    @app.put("/api/config")
    async def update_config(req: ConfigUpdateRequest):
        """update用户config"""
        from arh.data.database import DatabaseManager
        from arh.data.repository import UserConfigRepository
        from arh.core.config import get_config as get_arh_config

        try:
            arh_config = get_arh_config()
            db = DatabaseManager(arh_config.database.model_dump())
            db.create_tables()
            with db.get_session() as session:
                repo = UserConfigRepository(session)
                if req.keywords is not None:
                    repo.update_keywords("api_user", req.keywords)
                if req.focus_areas is not None:
                    repo.update_focus_areas("api_user", req.focus_areas)
                config = repo.get_or_create("api_user")
                return {"status": "ok", "keywords": config.keywords, "focus_areas": config.focus_areas}
        except Exception as e:
            logger.error(f"updateconfigfailed: {e}")
            raise HTTPException(status_code=500, detail=str(e))

    # ---- 对话管理 API ----

    @app.get("/api/conversations")
    async def list_conversations(session_id: str = Query(..., description="会话标识")):
        """column出指定会话's所有对话"""
        from arh.data.conversation import conversation_manager
        try:
            convs = conversation_manager.list_conversations(session_id)
            return {
                "conversations": [
                    {
                        "id": c.id,
                        "title": c.title,
                        "persona_id": c.persona_id,
                        "is_active": c.is_active,
                        "updated_at": str(c.updated_at) if c.updated_at else None,
                    }
                    for c in convs
                ]
            }
        except Exception as e:
            logger.error(f"column出对话failed: {e}")
            raise HTTPException(status_code=500, detail=str(e))

    @app.post("/api/conversations")
    async def create_conversation(req: ConversationCreateRequest):
        """新建对话"""
        from arh.data.conversation import conversation_manager
        try:
            conv_id = conversation_manager.new_conversation(
                session_id=req.session_id,
                title=req.title,
                platform_id=req.platform_id,
            )
            return {"status": "ok", "conversation_id": conv_id}
        except Exception as e:
            logger.error(f"create对话failed: {e}")
            raise HTTPException(status_code=500, detail=str(e))

    @app.post("/api/conversations/switch")
    async def switch_conversation(req: ConversationSwitchRequest):
        """切换to指定对话"""
        from arh.data.conversation import conversation_manager
        try:
            success = conversation_manager.switch_conversation(
                session_id=req.session_id,
                conv_id=req.conversation_id,
            )
            if success:
                return {"status": "ok", "conversation_id": req.conversation_id}
            else:
                raise HTTPException(status_code=404, detail="对话not存inornot属于该会话")
        except HTTPException:
            raise
        except Exception as e:
            logger.error(f"切换对话failed: {e}")
            raise HTTPException(status_code=500, detail=str(e))

    @app.delete("/api/conversations/{conversation_id}")
    async def delete_conversation(
        conversation_id: str,
        session_id: str = Query(..., description="会话标识"),
    ):
        """delete指定对话"""
        from arh.data.conversation import conversation_manager
        try:
            success = conversation_manager.delete_conversation(
                session_id=session_id,
                conv_id=conversation_id,
            )
            if success:
                return {"status": "ok"}
            else:
                raise HTTPException(status_code=404, detail="对话not存inornot属于该会话")
        except HTTPException:
            raise
        except Exception as e:
            logger.error(f"delete对话failed: {e}")
            raise HTTPException(status_code=500, detail=str(e))

    # ---- 人格管理 API ----

    @app.get("/api/personas")
    async def list_personas():
        """column出所有人格"""
        from arh.interaction.persona import persona_manager
        try:
            personas = persona_manager.list_all()
            return {
                "personas": [
                    {
                        "id": p.id,
                        "name": p.name,
                        "description": p.description,
                        "is_default": p.is_default,
                    }
                    for p in personas
                ]
            }
        except Exception as e:
            logger.error(f"column出生格failed: {e}")
            raise HTTPException(status_code=500, detail=str(e))

    @app.post("/api/personas")
    async def create_persona(req: PersonaCreateRequest):
        """create自定义人格"""
        from arh.interaction.persona import persona_manager
        try:
            persona = persona_manager.create(
                persona_id=req.id,
                name=req.name,
                system_prompt=req.system_prompt,
                description=req.description,
            )
            if persona:
                return {"status": "ok", "id": persona.id}
            else:
                raise HTTPException(status_code=400, detail="create人格failed")
        except HTTPException:
            raise
        except Exception as e:
            logger.error(f"create人格failed: {e}")
            raise HTTPException(status_code=500, detail=str(e))

    @app.put("/api/personas/{persona_id}")
    async def update_persona(persona_id: str, req: PersonaUpdateRequest):
        """update人格"""
        from arh.interaction.persona import persona_manager
        try:
            updates = {}
            if req.name is not None:
                updates["name"] = req.name
            if req.system_prompt is not None:
                updates["system_prompt"] = req.system_prompt
            if req.description is not None:
                updates["description"] = req.description

            if not updates:
                raise HTTPException(status_code=400, detail="没有update内容")

            success = persona_manager.update(persona_id, **updates)
            if success:
                return {"status": "ok"}
            else:
                raise HTTPException(status_code=404, detail="人格not存in")
        except HTTPException:
            raise
        except Exception as e:
            logger.error(f"update人格failed: {e}")
            raise HTTPException(status_code=500, detail=str(e))
