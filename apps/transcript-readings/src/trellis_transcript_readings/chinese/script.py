"""Tells Traditional from Simplified Chinese text.

The character lists were written for this project by a language model from its general knowledge
of Chinese; no conversion table or dictionary was copied, so no third-party licence applies. They hold common
characters only, which is enough to judge a whole transcript.
"""

from collections.abc import Sequence
from typing import Final

# Common characters that only Traditional writing uses, each beside its Simplified form below.
_TRADITIONAL: Final = (
    "這個們來時說會對為過發經還國學問題開關車門電話語請讓認識覺現見點樣麼嗎後從應當體樂愛書寫"
    "讀聽買賣錢銀長張場處東馬鳥魚麵飯館頭風飛機氣漢滿熱無燈爺媽謝貓豬雞鴨龍萬億與專業兩嚴豐"
    "臨麗舉義習鄉亂爭雲親僅價眾優傘偉傳傷餘兒黨興養內冊軍農衝決況淨準減幾憑擊劃劉則剛創別劇"
    "勸辦務動勵勞勢區醫華協單衛廠廳歷壓廚縣參雙變葉號嘆嚇噸啟吳員響團園圍圖圓聖塊堅壞壯聲備"
    "復夠夢奪奮獎婦寧寶實審宮寬賓尋導壽將爾塵嘗盡層屬歲島嶺幣帥師帳帶幫幹廣莊慶庫廟廢異棄彎"
    "彈強歸錄徹憶憂懷態總惡惱懸驚懼慘慣憤慮懶戲戰執擴掃揚擾撫搶護報擔擬擁攔撥擇掛擋擠揮撈損"
    "撿換據攪攜攝攤擺搖敵數斷舊顯曬曉暫術樸殺雜權條楊極構槍標樹樣橋檔樓橫檢歡歐殘毀畢湯溝沒"
    "淚潔淺澆測濟濃濤潤漲漸漁滲溫遊灣濕滯濫滅靈災爐點煉爛煙煩燒燙煥獨獅獄獵獻瑪環瓊畫暢療瘋"
    "癢盜盤鹽監蓋睜瞞礦碼磚確礙禮禍離種積稱穩窮竊競筆築簽簡籃類糧紀約紅純紗綱納紛紙紋紡線練"
    "組細織終紹經結給絡絕統絲繼續維綿緊緒綠網羅罰罷聯聰職肅腸膚腎腫脹膽勝脈臟腦腳脫臉臘藝節"
    "蘇蘋莖薦榮藥蓮獲營蕭藍蘭虛蟲雖蝦蝕蟻蠶蠟補裝褲規視覽覺觀觸譽計訂認譏討訓議訊記講許論設"
    "訪證評詞譯試詩誠話誕詢該詳語誤誘說誦請諸諾讀課誰調談謀謊諧謂謎謝謠謙謹譜警貝貞負貢財責"
    "賢敗賬貨質販貪貧購貫貴貸貿費賀賊資賓賜賞賠賴賺賽贈贊贏趙趕趨跡踐躍車軌軍軒軟較輔輕載輛"
    "輩輝輪輯輸轄轉轟辭辯邊遼達遷過邁運還這進遠違連遲選遜遞遺遙鄧鄭鄰郵醬釋裡鑒針釘釣鈣鈔鐘"
    "鋼鈴鉛銀銅銘銷鎖鋒錯錫錦鍵鍋鍛鎮鏡鐵鑰鑽長門閃閉問闖閒間悶鬧聞閱闊隊陽陰陣階際陸陳險"
    "隨隱隸難雛雙雜離霧靜響頁頂項順須頑顧頓頒預領頗頭頸頻顆題額顏願類顯風飄飛飢飯飲飼飽飾餅"
    "餓餘館饅馬馴駕駛駐駱騎騙騷驅驗驚髒鬆鬥鬧魚魯鮮鯨鳥鳳鳴鴨鴿鵝鶴鷹麥黃齊齒齡龍龜麵後裏著"
)
_SIMPLIFIED: Final = (
    "这个们来时说会对为过发经还国学问题开关车门电话语请让认识觉现见点样么吗后从应当体乐爱书写"
    "读听买卖钱银长张场处东马鸟鱼面饭馆头风飞机气汉满热无灯爷妈谢猫猪鸡鸭龙万亿与专业两严丰"
    "临丽举义习乡乱争云亲仅价众优伞伟传伤余儿党兴养内册军农冲决况净准减几凭击划刘则刚创别剧"
    "劝办务动励劳势区医华协单卫厂厅历压厨县参双变叶号叹吓吨启吴员响团园围图圆圣块坚坏壮声备"
    "复够梦夺奋奖妇宁宝实审宫宽宾寻导寿将尔尘尝尽层属岁岛岭币帅师帐带帮干广庄庆库庙废异弃弯"
    "弹强归录彻忆忧怀态总恶恼悬惊惧惨惯愤虑懒戏战执扩扫扬扰抚抢护报担拟拥拦拨择挂挡挤挥捞损"
    "捡换据搅携摄摊摆摇敌数断旧显晒晓暂术朴杀杂权条杨极构枪标树样桥档楼横检欢欧残毁毕汤沟没"
    "泪洁浅浇测济浓涛润涨渐渔渗温游湾湿滞滥灭灵灾炉点炼烂烟烦烧烫焕独狮狱猎献玛环琼画畅疗疯"
    "痒盗盘盐监盖睁瞒矿码砖确碍礼祸离种积称稳穷窃竞笔筑签简篮类粮纪约红纯纱纲纳纷纸纹纺线练"
    "组细织终绍经结给络绝统丝继续维绵紧绪绿网罗罚罢联聪职肃肠肤肾肿胀胆胜脉脏脑脚脱脸腊艺节"
    "苏苹茎荐荣药莲获营萧蓝兰虚虫虽虾蚀蚁蚕蜡补装裤规视览觉观触誉计订认讥讨训议讯记讲许论设"
    "访证评词译试诗诚话诞询该详语误诱说诵请诸诺读课谁调谈谋谎谐谓谜谢谣谦谨谱警贝贞负贡财责"
    "贤败账货质贩贪贫购贯贵贷贸费贺贼资宾赐赏赔赖赚赛赠赞赢赵赶趋迹践跃车轨军轩软较辅轻载辆"
    "辈辉轮辑输辖转轰辞辩边辽达迁过迈运还这进远违连迟选逊递遗遥邓郑邻邮酱释里鉴针钉钓钙钞钟"
    "钢铃铅银铜铭销锁锋错锡锦键锅锻镇镜铁钥钻长门闪闭问闯闲间闷闹闻阅阔队阳阴阵阶际陆陈险"
    "随隐隶难雏双杂离雾静响页顶项顺须顽顾顿颁预领颇头颈频颗题额颜愿类显风飘飞饥饭饮饲饱饰饼"
    "饿余馆馒马驯驾驶驻骆骑骗骚驱验惊脏松斗闹鱼鲁鲜鲸鸟凤鸣鸭鸽鹅鹤鹰麦黄齐齿龄龙龟面后里着"
)
# Written in both scripts (the Simplified forms are words of their own in Traditional text, and
# 著 is used in Simplified text), so they say nothing.
_AMBIGUOUS: Final = frozenset("著后里面干松斗云复几丑")

_TRADITIONAL_ONLY: Final = frozenset(_TRADITIONAL) - frozenset(_SIMPLIFIED) - _AMBIGUOUS
_SIMPLIFIED_ONLY: Final = frozenset(_SIMPLIFIED) - frozenset(_TRADITIONAL) - _AMBIGUOUS


def is_mostly_traditional(texts: Sequence[str]) -> bool:
    """Judged on the characters that tell the two apart, over the whole transcript."""
    traditional = sum(char in _TRADITIONAL_ONLY for text in texts for char in text)
    simplified = sum(char in _SIMPLIFIED_ONLY for text in texts for char in text)
    return traditional > simplified
