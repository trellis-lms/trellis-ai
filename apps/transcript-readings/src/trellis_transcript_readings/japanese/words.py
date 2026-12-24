"""Japanese word lists.

Written for this project by a language model from its general knowledge of Japanese. Nothing was
copied or derived from a corpus, a dictionary or another word list, so no third-party licence applies to this
file. No native speaker has checked it.
"""

from typing import Final


def _words(text: str) -> frozenset[str]:
    return frozenset(text.split())


# Nouns before の方 that make it かた, "a person".
PERSON: Final = _words("""
    人 女性 男性 女 男 ゲスト 客 お客 皆 皆様 担当 担当者 学生 生徒 先生 会員 社員 店員 職員 住民 市民
    国民 読者 視聴者 参加者 出演者 司会者 関係者 利用者 初心者 経験者 子供 子ども お子さん 大人 親 両親
    家族 友人 友達 夫婦 年配 高齢者 若者 患者 選手 作者 著者 独身 地元 一般 女の子 男の子
""")
PERSON_SUFFIXES: Final = ("者", "員", "さん", "様", "くん", "ちゃん", "士")

# Organisations before の方, which may be the people there or the direction of the place.
GROUP: Final = _words("会社 お店 店 局 事務所 学校 病院 役所 チーム グループ 社")

# Proper nouns everyone reads one way, so they are not marked for being proper nouns. Matched whole,
# or with one of the suffixes removed.
WELL_KNOWN: Final = _words("""
    日本 中国 韓国 北朝鮮 台湾 米国 アメリカ 英国 イギリス フランス ドイツ イタリア スペイン ロシア
    インド タイ ベトナム カナダ ブラジル オーストラリア 欧州 アジア ヨーロッパ アフリカ
    北海道 青森 岩手 宮城 秋田 山形 福島 茨城 栃木 群馬 埼玉 千葉 東京 神奈川 新潟 富山 石川 福井
    山梨 長野 岐阜 静岡 愛知 三重 滋賀 京都 大阪 兵庫 奈良 和歌山 鳥取 島根 岡山 広島 山口 徳島 香川
    愛媛 高知 福岡 佐賀 長崎 熊本 大分 宮崎 鹿児島 沖縄
    札幌 仙台 横浜 名古屋 神戸 北九州 新宿 渋谷 池袋 銀座 浅草 品川 北京 上海 香港 ソウル パリ ロンドン
    ニューヨーク ワシントン
    九州 四国 本州 関東 関西 東北 近畿 中部 富士山
    早稲田 慶應義塾 一橋 東京工業 明治
    自民 自由民主 立憲民主 公明 共産 国民民主 民主 社民 維新 日本維新の会 国民新党
""")
WELL_KNOWN_SUFFIXES: Final = ("大学", "政府", "都", "道", "府", "県", "市", "区", "党")

# Fixed names whose 日本 is officially にっぽん.
NIPPON_NAMES: Final = (
    "日本銀行",
    "日本郵政",
    "日本郵便",
    "日本放送協会",
    "日本武道館",
    "日本体育大学",
    "日本医科大学",
    "大日本",
)

# Words with two or more readings that are all in everyday use and that only the meaning separates.
# Always marked, unless a rule has settled the reading from the words around.
TWO_WAY: Final = _words("""
    人気 上手 下手 市場 最中 大勢 辛 辛い 辛かっ 表 開い 生 一日 一方 一行 一時 大事 大家 仮名
    色紙 風車 分別 見物 心中 目下 寒気 清水 気質 通っ 汚れ 怒っ 抱い 弾い 避け 止め 臭い 冷め 覚め
    行き 世論 得る 額
""")

# Common words the dictionary also lists with an unrelated reading that is rare in speech.
SETTLED_WORDS: Final = _words("今日 明日 昨日 一人 二人 大人")

# A lone kanji that the dictionary gives more than one reading but that, standing as a word of its
# own, is nearly always read as here (katakana, as the dictionary writes it). Other lone kanji with
# several readings are marked.
SETTLED_KANJI: Final = frozenset(
    tuple(pair.split(":"))
    for pair in _words("""
    皆:ミナ 卵:タマゴ 星:ホシ
    彼:カレ 誰:ダレ 我:ワレ 何:ナニ 何:ナン 私:ワタシ 僕:ボク 君:キミ 人:ヒト 人:ニン
    人:ジン 物:モノ 事:コト 時:トキ 時:ジ 所:トコロ 年:ネン 年:トシ 月:ツキ 月:ガツ
    日:ヒ 日:ニチ 週:シュウ 朝:アサ 昼:ヒル 夜:ヨル 今:イマ 前:マエ 上:ウエ 下:シタ
    中:ナカ 中:チュウ 中:ジュウ 外:ソト 先:サキ 次:ツギ 横:ヨコ 右:ミギ 左:ヒダリ 北:キタ
    南:ミナミ 東:ヒガシ 西:ニシ 手:テ 足:アシ 目:メ 目:モク 口:クチ 耳:ミミ 顔:カオ
    頭:アタマ 体:カラダ 心:ココロ 声:コエ 力:チカラ 気:キ 名:ナ 名:メイ 家:イエ 国:クニ
    国:コク 町:マチ 村:ムラ 市:シ 県:ケン 店:ミセ 店:テン 駅:エキ 道:ミチ 車:クルマ
    本:ホン 紙:カミ 字:ジ 話:ハナシ 話:ワ 歌:ウタ 色:イロ 形:カタチ 音:オト 水:ミズ
    火:ヒ 木:キ 花:ハナ 山:ヤマ 川:カワ 海:ウミ 空:ソラ 雨:アメ 雪:ユキ 風:カゼ
    土:ツチ 石:イシ 金:カネ 金:キン 円:エン 肉:ニク 魚:サカナ 酒:サケ 米:コメ 茶:チャ
    犬:イヌ 猫:ネコ 鳥:トリ 子:コ 親:オヤ 父:チチ 母:ハハ 兄:アニ 姉:アネ 弟:オトウト
    妹:イモウト 夫:オット 妻:ツマ 男:オトコ 女:オンナ 友:トモ 神:カミ 王:オウ 様:サマ 様:ヨウ
    的:テキ 性:セイ 化:カ 者:シャ 者:モノ 員:イン 用:ヨウ 感:カン 会:カイ 回:カイ
    度:ド 度:タビ 分:ブン 分:フン 部:ブ 点:テン 面:メン 式:シキ 型:ガタ 力:リョク
    後:ゴ 側:ガワ 別:ベツ 全:ゼン 各:カク 新:シン 旧:キュウ 当:トウ 約:ヤク 第:ダイ
    毎:マイ 元:モト 他:ホカ 為:タメ 訳:ワケ 春:ハル 夏:ナツ 秋:アキ 冬:フユ 夢:ユメ
    恋:コイ 愛:アイ 命:イノチ 旅:タビ 窓:マド 席:セキ 箱:ハコ 服:フク 靴:クツ 傘:カサ
    鍵:カギ 机:ツクエ 椅:イ 皿:サラ 鍋:ナベ 塩:シオ 油:アブラ 味:アジ 量:リョウ 数:カズ
    線:セン 列:レツ 組:クミ 組:グミ 枚:マイ 台:ダイ 歳:サイ 才:サイ 秒:ビョウ 曲:キョク
    絵:エ 案:アン 例:レイ 説:セツ 差:サ 率:リツ 賞:ショウ 軍:グン 府:フ 都:ト
    区:ク 号:ゴウ 版:バン 派:ハ 系:ケイ 論:ロン 法:ホウ 制:セイ 費:ヒ 料:リョウ
    代:ダイ 価:カ 額:ガク 層:ソウ 館:カン 場:バ 場:ジョウ 園:エン 院:イン 室:シツ
    社:シャ 局:キョク 課:カ 庁:チョウ 省:ショウ 党:トウ 団:ダン 隊:タイ 班:ハン
""")
)
