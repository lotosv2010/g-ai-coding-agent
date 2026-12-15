"""技能：三个来源的接入，以及 `/skills` 用的只读查询。

来源按优先级从低到高排列（deepagents 的规则是「后加载者覆盖同名技能」）：

| 虚拟路径 | 宿主目录 | 谁能改 |
| --- | --- | --- |
| `/skills/builtin/` | 包内 `skills/` | 随版本发布，只读 |
| `/skills/user/` | `~/.gaca/skills/` | 用户自己写，跨项目复用 |
| `/skills/project/` | `<项目根>/.gaca/skills/` | 跟随仓库 |

查询复用框架的解析器（`_list_skills_with_errors`），不自己实现 frontmatter 解析：
校验规则、覆盖顺序与「模型看到的清单」必须与 `SkillsMiddleware` 完全一致，
两套实现迟早漂移。这里读的是同一个 backend，因此 `/skills` 显示的就是模型看到的内容。
"""

from __future__ import annotations

from dataclasses import dataclass
from importlib.resources import files
from pathlib import Path
from typing import TYPE_CHECKING

from deepagents.middleware.skills import _list_skills_with_errors

if TYPE_CHECKING:
    from deepagents.backends.protocol import BackendProtocol

__all__ = [
    "BUILTIN_SKILLS_VIRTUAL_DIR",
    "PROJECT_SKILLS_VIRTUAL_DIR",
    "SKILLS_SOURCES",
    "SKILLS_SOURCE_LABELS",
    "SKILLS_VIRTUAL_DIR",
    "USER_SKILLS_VIRTUAL_DIR",
    "SkillEntry",
    "builtin_skills_dir",
    "skill_catalog",
]

SKILLS_VIRTUAL_DIR = "/skills"
BUILTIN_SKILLS_VIRTUAL_DIR = f"{SKILLS_VIRTUAL_DIR}/builtin"
USER_SKILLS_VIRTUAL_DIR = f"{SKILLS_VIRTUAL_DIR}/user"
PROJECT_SKILLS_VIRTUAL_DIR = f"{SKILLS_VIRTUAL_DIR}/project"

#: 包内技能目录名（与 `prompts/` 同级；纯数据目录，不是 Python 包）。
BUILTIN_SKILLS_DIR_NAME = "skills"

#: 加载顺序即优先级：靠后的同名技能覆盖靠前的。
SKILLS_SOURCES: tuple[str, ...] = (
    f"{BUILTIN_SKILLS_VIRTUAL_DIR}/",
    f"{USER_SKILLS_VIRTUAL_DIR}/",
    f"{PROJECT_SKILLS_VIRTUAL_DIR}/",
)

#: `/skills` 的展示标签；键与 `SKILLS_SOURCES` 一致（带尾斜杠）。
SKILLS_SOURCE_LABELS: dict[str, str] = {
    f"{BUILTIN_SKILLS_VIRTUAL_DIR}/": "内置",
    f"{USER_SKILLS_VIRTUAL_DIR}/": "用户",
    f"{PROJECT_SKILLS_VIRTUAL_DIR}/": "项目",
}


def builtin_skills_dir() -> Path:
    """包内技能目录的宿主路径。

    用 `importlib.resources` 定位而不是拼 `__file__`：wheel 安装下 `__file__`
    可能指向不存在的路径。zip 安装（非解包）时这里拿不到真实目录，
    框架会按「源目录不存在」给出加载告警，不静默失败。
    """
    return Path(str(files("g_ai_coding_agent").joinpath(BUILTIN_SKILLS_DIR_NAME)))


@dataclass(frozen=True, slots=True)
class SkillEntry:
    """`/skills` 的一行；`source` 是来源的虚拟路径，展示时再映射成中文标签。"""

    name: str
    description: str
    source: str
    #: `SKILL.md` 的虚拟路径，模型按它 `read_file` 读全文。
    path: str

    @property
    def label(self) -> str:
        return SKILLS_SOURCE_LABELS.get(self.source, self.source)


def skill_catalog(backend: BackendProtocol) -> tuple[list[SkillEntry], list[str]]:
    """按 `SKILLS_SOURCES` 顺序读取技能，同名后者覆盖前者，返回（技能，源错误）。

    合并方式与 `SkillsMiddleware.before_agent` 一致：用 dict 按名覆盖，
    被覆盖的技能仍留在**首次出现**的位置，不会挪到后面。
    """
    merged: dict[str, SkillEntry] = {}
    errors: list[str] = []
    for source in SKILLS_SOURCES:
        found, error = _list_skills_with_errors(backend, source)
        if error is not None:
            errors.append(error)
        for meta in found:
            merged[meta["name"]] = SkillEntry(
                name=meta["name"],
                description=meta["description"],
                source=source,
                path=meta["path"],
            )
    return list(merged.values()), errors
