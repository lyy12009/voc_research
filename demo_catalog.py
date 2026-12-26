"""Synthetic classroom catalog. The first lesson keeps the original storage layout."""
from sandbox_store import initial

CATALOG = {
    '第 1 冊': {
        '第 1 課　日常生活': initial()['words'],
        '第 2 課　買水果': [
            ['蘋果', 'píngguǒ', 'apple', '這個紅色的＿＿很甜。', '', 'táo'],
            ['香蕉', 'xiāngjiāo', 'banana', '我買了一串＿＿。', '', 'chuối'],
            ['西瓜', 'xīguā', 'watermelon', '夏天吃冰涼的＿＿很舒服。', '', 'dưa hấu'],
        ],
    },
    '第 2 冊': {
        '第 1 課　城市交通': [
            ['捷運', 'jiéyùn', 'metro', '我每天搭＿＿上班。', '', 'tàu điện ngầm'],
            ['車站', 'chēzhàn', 'station', '我們約在＿＿門口見面。', '', 'nhà ga'],
            ['地圖', 'dìtú', 'map', '請在＿＿上找出臺北。', '', 'bản đồ'],
        ],
        '第 2 課　週末活動': [
            ['游泳', 'yóuyǒng', 'swim', '天氣很熱，我想去海邊＿＿。', '', 'bơi'],
            ['爬山', 'páshān', 'hike', '週末我們一起去＿＿吧。', '', 'leo núi'],
            ['野餐', 'yěcān', 'picnic', '大家帶著午餐去公園＿＿。', '', 'dã ngoại'],
        ],
    },
}


def lesson_data(root, book, lesson):
    number = list(CATALOG).index(book) + 1
    index = list(CATALOG[book]).index(lesson) + 1
    key = f'B{number}L{index}'
    if key == 'B1L1':
        return key, root
    courses = root.setdefault('courses', {})
    if key not in courses:
        courses[key] = dict(version=0, words=CATALOG[book][lesson], days={})
    return key, courses[key]
