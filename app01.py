import sqlite3
from flask import Flask, abort, render_template
import pandas as pd
from flask import request
import requests
from bs4 import BeautifulSoup
from datetime import date as dt
from pathlib import Path

# flaskアプリ本体を作って、それをappという変数に入れる
app = Flask(__name__)
BASE_DIR = Path(__file__).resolve().parent
app.config['DATABASE'] = BASE_DIR / 'equal_love_app01.db'
# 非公開の分析用ファイル。static 配下に置いたり、配信したりしない。
app.config['LYRICS_EXCEL'] = BASE_DIR / 'equal_love_lyrics.xlsx'

# このURLにアクセスされたら、下の関数を実行する
# "/"はトップページを意味する
@app.route("/")
def index():
     return render_template("index.html")

# メンバー一覧ページ
@app.route("/members")
def members():
    conn = sqlite3.connect(app.config['DATABASE'])
    cursor = conn.cursor()

    cursor.execute("select id, name from members")
    rows = cursor.fetchall()

    conn.close()

    return render_template("members.html", members=rows)

# メンバー詳細ページ
# <member_id>はURLパラメータとして受け取る
@app.route("/members/<int:member_id>")
def member_detail(member_id):
     conn = sqlite3.connect(app.config['DATABASE'])
     conn.row_factory = sqlite3.Row
     cursor = conn.cursor()

     cursor.execute("select id, name, birthday, birth_place, height, blood_type from members where id = ?",
                    (member_id,))

     member = cursor.fetchone()
     if member is None:
         conn.close()
         abort(404)


    # センター曲の表示,曲のidの取得
     cursor = conn.cursor()

     cursor.execute('''
                    select song_title,songs.id
                    from center_member
                    join songs
                    on songs.title = center_member.song_title
                    where center_member.member_id = ?
                    ''',
                    (member_id,))

     center_songs = cursor.fetchall()

     conn.close()

     return render_template("member_detail.html", member=member, center_songs=center_songs)


# 楽曲一覧ページ
@app.route("/songs")
def songs():
    #URLから並べ替えの方法を取得
    sort =  request.args.get("sort", "desc")

    conn = sqlite3.connect(app.config['DATABASE'])

    cursor = conn.cursor()
    # cursor.execute("select * from songs")
    if sort == "asc":
        cursor.execute("select id, title, release_date from songs order by release_date asc")
    else:
        cursor.execute("select id, title, release_date from songs order by release_date desc")
    rows = cursor.fetchall()

    conn.close()

    return render_template("songs.html", songs=rows, sort=sort)

# 楽曲詳細ページ
@app.route("/songs/<int:song_id>")
def song_detail(song_id):
    conn = sqlite3.connect(app.config['DATABASE'])
    cursor = conn.cursor()

    cursor.execute("select id, title, release_date from songs where id = ?",
                   (song_id,))

    song = cursor.fetchone()
    conn.close()
    if song is None:
        abort(404)


    # センターメンバーの表示
    conn = sqlite3.connect(app.config['DATABASE'])
    cursor = conn.cursor()

    cursor.execute('''
                    select members.name, members.id
                    from center_member
                    join members
                    on center_member.member_id = members.id
                    where center_member.song_title = ?
                    ''',
                    (song[1],))

    centers = cursor.fetchall()
    conn.close()

    # 非公開Excelをサーバー内だけで集計し、テンプレートには集計結果のみ渡す。
    try:
        df = pd.read_excel(app.config['LYRICS_EXCEL'], sheet_name=song[1])

        # 歌唱メンバーの分類
        def classify_lyrics(lyrics_member):
            if pd.isna(lyrics_member):
                return None

            elif lyrics_member == 'ALL':
                return 'ALL'
            
            elif '・' in lyrics_member:
                return '複数人'


            else:
                return '1人'

        # df['part_type'] = df['part_member'].apply(classify_lyrics)

        # 連続するALL・歌詞メンバーを1つにまとめる
        mask = df['part_member'] == df['part_member'].shift()
        df.loc[mask, 'part_member'] = None



        df['part_type'] = df['part_member'].apply(classify_lyrics)
        counts_part_type = df['part_type'].value_counts()

        types = counts_part_type.index.tolist()
        type_values = counts_part_type.values.tolist()

        # 欠損値を削除・ALLを除外
        parts = df['part_member'].dropna()
        parts = parts[parts != 'ALL']

        # 複数人の歌唱を分割して1人ずつ展開
        parts = parts.str.split('・').explode()

        #　メンバー別の歌唱回数
        counts = parts.value_counts()
        # print(counts)

        members = counts.index.tolist()
        values = counts.values.tolist()

    except (OSError, ValueError, ImportError, KeyError):
        # Excel・対象シート・分析列・読み込みエンジンがない環境でも情報表示を続ける。
        types = []
        type_values = []
        members = []
        values = []
        


    return render_template("song_detail.html", song=song, 
                           centers=centers,
                           types=types, type_values=type_values,
                           members=members, values=values)

#　スケジュール取得関数
def get_schedule(year, month):
    url = f"https://equal-love.jp/schedule/calender/{year}/{month}/?cat=L_ALL,live02,live03,live04,live05,live06,live07"

    print(url)
    response = requests.get(url)

    # print(response.status_code)

    soup = BeautifulSoup(response.text, "html.parser")

    html = soup.prettify()

    year = soup.find("span", class_="year").get_text(strip=True)
    month = soup.find("span", class_="month").get_text(strip=True)

    year = int(year)
    month = int(month)
    weekdays = ["月", "火", "水", "木", "金", "土", "日"]

    schedules = []

    cells = soup.find_all("div", class_="cell")

    for cell in cells:
        date = cell.find("span", class_="date")
        day = date.get_text(strip=True)
        #　日付が空ならスキップ
        if day == "":
            continue
        links = cell.find_all("a")

        if day:
            weekday = weekdays[dt(year, month, int(day)).weekday()]

        else:
            weekday = ""


        events = []

        for link in links:
            title = link.find("span", class_="tit")
            category = link.find("span", class_="cat")
            href = link.get("href")

            events.append({
                "category": category.get_text(strip=True),
                "title": title.get_text(strip=True),
                "url": "https://equal-love.jp" + href
                })

        schedules.append({
            "year": year,
            "month": month,
            "date": day,
            "weekday": weekday,
            "events": events
            })

    return schedules

# スケジュールページ
@app.route("/schedule")
def schedule():
    today = dt.today()

    year = request.args.get("year", today.year, type=int)
    month = request.args.get("month", today.month, type=int)

    if month == 1:
        prev_year = year -1
        prev_month = 12
    else:
        prev_year = year
        prev_month = month - 1

    if month == 12:
        next_year = year + 1
        next_month = 1
    else:
        next_year = year
        next_month = month + 1

    print(prev_year, prev_month)
    print(next_year, next_month)

    schedules = get_schedule(year, month)
    
    return render_template("schedule.html", schedules=schedules,
                           prev_year=prev_year, prev_month=prev_month,
                           next_year=next_year, next_month=next_month)

if __name__ == "__main__":
    app.run(debug=False)
