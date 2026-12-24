"""Chinese word lists.

Written for this project by a language model from its general knowledge of Mandarin. Nothing was
copied or derived from a corpus, a dictionary or another word list, so no third-party licence applies to this
file. No native speaker has checked it.
"""

from typing import Final


def _words(text: str) -> tuple[str, ...]:
    return tuple(text.split())


# Two-character words whose second syllable is normally said with the light tone.
LIGHT: Final = _words("""
    时候 朋友 衣服 东西 喜欢 清楚 名字 事情 多少 认识 知道 先生 学生 明白 漂亮 便宜 舒服 聪明 热闹
    麻烦 告诉 觉得 记得 晓得 认得 懂得 咱们 我们 你们 他们 她们 它们 人们 这么 那么 什么 怎么 头发
    眼睛 耳朵 嘴巴 鼻子 尾巴 脑袋 窗户 钥匙 太阳 月亮 星星 爸爸 妈妈 哥哥 姐姐 弟弟 妹妹 爷爷
    奶奶 叔叔 婆婆 宝宝 娃娃 谢谢 意思 关系 地方 收拾 商量 打扫 打听 打算 暖和 凉快 客气 干净 结实
    力气 脾气 活泼 糊涂 马虎 厉害 模糊 消息 休息 豆腐 葡萄 萝卜 蘑菇 馒头 石头 舌头 木头 枕头 拳头
    里头 前头 后头 外头 上头 下头 丫头 骨头 孩子 儿子 房子 桌子 椅子 袜子 裤子 帽子 筷子 杯子 盘子
    瓶子 包子 饺子 样子 日子 句子 本子 盒子 袋子 叶子 种子 鞋子 裙子 镜子 刀子 影子 嫂子 师傅 故事
    招呼 福气 运气 部分 妥当 稳当 行李 合同 困难
""")
# Words after 当 in which it is dāng: "to work as".
OCCUPATIONS: Final = _words("""
    画家 老师 医生 护士 律师 警察 司机 演员 歌手 作家 记者 主持人 工程师 科学家 厨师 飞行员 宇航员
    兵 官 爸爸 妈妈 领导 经理 老板 评委 导演 翻译 模特 学生 班长 志愿者
""")
# Objects before which 教 is jiāo, "to teach" someone.
TAUGHT: Final = _words("大家 我 你 他 她 孩子 学生 小朋友 朋友们 别人 人家")
# Characters before 教 that make it a religion or a doctrine (道教, 宗教).
RELIGION_BEFORE: Final = "道佛宗天回督主兰儒"
# Words in which 了 is liǎo.
LIAO: Final = _words("""
    了解 了不起 了结 了如指掌 了却 了断 了事 了得 一了百了 不了了之 没完没了 终了 未了 知了 明了
    一目了然 了然 临了 私了 公了 了无 直截了当 简捷了当
""")
# Verbs ending in 得, after which 了 is the particle le.
VERBS_WITH_DE: Final = _words(
    "取得 获得 觉得 记得 懂得 显得 值得 赢得 变得 使得 舍得 晓得 认得 博得 落得"
)
# Adverbials after which 地 is the particle de.
ADVERBIALS: Final = _words("""
    非常 特别 十分 不断 仔细 认真 孤独 小心 努力 开心 高兴 慢慢 轻轻 悄悄 静静 默默 渐渐 深深 紧紧
    好好 大大 拼命 使劲 突然 忽然 自然 安静 顺利 成功 勇敢 热情 积极 主动 自由 幸福 快乐 痛快 简单
    随便 不停 不住 一直 持续 频繁 迅速 缓缓 急忙 连忙 匆匆 飞快 温柔 耐心 坚定 激动 兴奋 紧张 生气
    难过 伤心 无奈 正式 彻底 完全 真正 具体 明确 清晰 直接 间接 自觉 由衷 衷心 清楚 偶然 依然 仍然
    显然 居然
""")
# Words that start with 地 and keep its full reading even after an adverbial.
DI_NOUNS: Final = _words("""
    地方 地理 地区 地球 地点 地铁 地上 地下 地面 地图 地址 地带 地位 地震 地毯 地板 地道 地步 地段
    地摊 地暖 地形 地势 地主 地狱 地瓜
""")
