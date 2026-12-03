"""
Skill 注册系统
直接将 Skill 函数转换为 OpenAI function calling 格式
"""
from typing import Dict, Any, List, Callable, Optional
from dataclasses import dataclass
import inspect
import asyncio
from loguru import logger


@dataclass
class SkillParameter:
    """Skill 参数定义"""
    name: str
    type: str  # "string", "number", "integer", "boolean", "object", "array"
    description: str
    required: bool = False
    enum: Optional[List[str]] = None


class SkillRegistry:
    """
    Skill 注册表

    存储 Skill 函数并提供执行和格式转换能力。
    支持渐进式加载：
    - register_lazy 延迟到首次执行才构造函数（昂贵 Skill 按需创建）；
    - to_openai_format 可按白名单过滤并缓存结果。
    """

    def __init__(self):
        self.skills: Dict[str, Dict[str, Any]] = {}
        self._openai_cache: Dict[Optional[tuple], List[Dict[str, Any]]] = {}

    def register(
        self,
        name: str,
        function: Callable,
        description: str,
        parameters: List[SkillParameter]
    ):
        """
        注册 Skill

        Args:
            name: Skill 名称
            function: Skill 函数（async 或 sync）
            description: Skill 描述
            parameters: 参数列表
        """
        self.skills[name] = {
            'function': function,
            'description': description,
            'parameters': parameters,
            'is_async': inspect.iscoroutinefunction(function),
            'lazy': False,
        }
        self._openai_cache.clear()
        logger.debug(f"Registered skill: {name}")

    def register_lazy(
        self,
        name: str,
        factory: Callable[[], Callable],
        description: str,
        parameters: List[SkillParameter]
    ):
        """
        注册懒加载 Skill：首次执行时才调用 factory 构造真实函数

        Args:
            name: Skill 名称
            factory: 无参工厂，返回真实 Skill 函数（async 或 sync）
            description: Skill 描述
            parameters: 参数列表
        """
        self.skills[name] = {
            'function': factory,
            'description': description,
            'parameters': parameters,
            'is_async': None,
            'lazy': True,
            'resolved': False,
        }
        self._openai_cache.clear()
        logger.debug(f"Registered lazy skill: {name}")

    def get(self, name: str) -> Optional[Dict[str, Any]]:
        """获取 Skill"""
        return self.skills.get(name)

    def get_all(self) -> Dict[str, Dict[str, Any]]:
        """获取所有 Skills"""
        return self.skills

    async def execute(self, name: str, **kwargs) -> Dict[str, Any]:
        """
        执行 Skill

        Args:
            name: Skill 名称
            **kwargs: Skill 参数

        Returns:
            Skill 执行结果
        """
        skill = self.skills.get(name)
        if not skill:
            error_msg = f"Skill not found: {name}"
            logger.error(error_msg)
            return {
                "success": False,
                "error": error_msg
            }

        try:
            if skill.get('lazy') and not skill.get('resolved'):
                factory = skill['function']
                if inspect.iscoroutinefunction(factory):
                    function = await factory()
                else:
                    function = factory()
                skill['function'] = function
                skill['is_async'] = inspect.iscoroutinefunction(function)
                skill['resolved'] = True
                logger.debug(f"Resolved lazy skill: {name}")

            logger.debug(f"Executing skill: {name} with args: {kwargs}")

            if skill['is_async']:
                # Async skill
                result = await skill['function'](**kwargs)
            else:
                # Sync skill - run in executor
                loop = asyncio.get_event_loop()
                result = await loop.run_in_executor(
                    None,
                    lambda: skill['function'](**kwargs)
                )

            logger.debug(f"Skill {name} completed successfully")
            return result

        except Exception as e:
            error_msg = f"Skill execution failed: {name} - {str(e)}"
            logger.error(error_msg)
            return {
                "success": False,
                "error": error_msg,
                "skill": name
            }

    def to_openai_format(
        self, allowed_tools: Optional[List[str]] = None
    ) -> List[Dict[str, Any]]:
        """
        转换为 OpenAI function calling 格式

        Args:
            allowed_tools: 白名单；None 表示暴露全部。结果按白名单缓存。

        Returns:
            OpenAI tools 格式的列表
        """
        key = tuple(sorted(allowed_tools)) if allowed_tools is not None else None
        cached = self._openai_cache.get(key)
        if cached is not None:
            return cached

        tools = []

        for name, skill in self.skills.items():
            if allowed_tools is not None and name not in allowed_tools:
                continue
            properties = {}
            required = []

            for param in skill['parameters']:
                prop = {
                    'type': param.type,
                    'description': param.description
                }
                if param.enum:
                    prop['enum'] = param.enum

                properties[param.name] = prop

                if param.required:
                    required.append(param.name)

            tools.append({
                'type': 'function',
                'function': {
                    'name': name,
                    'description': skill['description'],
                    'parameters': {
                        'type': 'object',
                        'properties': properties,
                        'required': required
                    }
                }
            })

        self._openai_cache[key] = tools
        return tools
