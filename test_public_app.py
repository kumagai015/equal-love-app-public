"""公開版の情報制限と、非公開Excelが任意であることの回帰テスト。"""

from pathlib import Path
from contextlib import closing
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from bs4 import BeautifulSoup
from flask import template_rendered
import pandas as pd

import app01


class PublicAppTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.original_config = app01.app.config.copy()
        self.addCleanup(app01.app.config.update, self.original_config)
        database = Path(self.temp.name) / 'test.db'
        with closing(sqlite3.connect(database)) as conn:
            conn.executescript('''
                CREATE TABLE members (
                    id INTEGER PRIMARY KEY, name TEXT, blood_type TEXT,
                    height INTEGER, birth_place TEXT, birthday TEXT,
                    hobby TEXT, skills TEXT, color1 TEXT, color2 TEXT,
                    image_url TEXT, license TEXT
                );
                CREATE TABLE songs (id INTEGER PRIMARY KEY, title TEXT, release_date TEXT);
                CREATE TABLE center_member (member_id INTEGER, song_title TEXT);
                INSERT INTO members VALUES (
                    1, 'テストメンバー', 'A型', 160, '東京都', '2000-01-01',
                    'PRIVATE_HOBBY', 'PRIVATE_SKILLS', NULL, NULL,
                    'https://example.com/PRIVATE_PHOTO.jpg', 'PRIVATE_LICENSE'
                );
                INSERT INTO songs VALUES (1, 'テスト曲', '2020-01-01');
                INSERT INTO songs VALUES (2, '新しい曲', '2021-01-01');
                INSERT INTO center_member VALUES (1, 'テスト曲');
            ''')
        app01.app.config.update(
            TESTING=True, DATABASE=database,
            LYRICS_EXCEL=Path(self.temp.name) / 'missing.xlsx',
        )
        self.client = app01.app.test_client()
        self.contexts = []

        def capture(sender, template, context, **extra):
            self.contexts.append(context)

        template_rendered.connect(capture, app01.app, weak=False)
        self.addCleanup(template_rendered.disconnect, capture, app01.app)

    def page(self, path):
        response = self.client.get(path)
        self.assertEqual(response.status_code, 200, path)
        return BeautifulSoup(response.data, 'html.parser')

    def test_member_cards_keep_names_links_and_exclude_photos(self):
        page = self.page('/members')
        self.assertEqual(page.select_one('.member-card')['href'], '/members/1')
        self.assertEqual(page.select_one('.member-card-nameplate').get_text(strip=True), 'テストメンバー')
        self.assertIsNone(page.find('img'))
        self.assertEqual(len(self.contexts[-1]['members'][0]), 2)
        self.assertNotIn('PRIVATE_', str(page))

    def test_member_profile_has_only_four_facts_and_center_links(self):
        page = self.page('/members/1')
        self.assertEqual([x.get_text() for x in page.select('.member-profile-fact dt')],
                         ['生年月日', '出身地', '身長', '血液型'])
        self.assertEqual(page.select_one('.member-center-song')['href'], '/songs/1')
        self.assertIsNone(page.find('img'))
        self.assertNotIn('PRIVATE_', str(page))
        self.assertEqual(set(self.contexts[-1]['member'].keys()),
                         {'id', 'name', 'birthday', 'birth_place', 'height', 'blood_type'})

    def test_aggregates_preserved_and_raw_lyrics_never_reach_template_or_html(self):
        secret = 'PRIVATE_LYRIC_CANARY_<script>秘密の本文</script>'
        frame = pd.DataFrame({
            'lyrics_text': [secret] * 8,
            'part_member': ['甲', '甲', '甲・乙', None, 'ALL', 'ALL', '乙', '甲'],
        })
        with patch.object(app01.pd, 'read_excel', return_value=frame):
            page = self.page('/songs/1')
        context = self.contexts[-1]
        self.assertEqual(dict(zip(context['members'], context['values'])), {'甲': 3, '乙': 2})
        self.assertEqual(dict(zip(context['types'], context['type_values'])),
                         {'1人': 3, '複数人': 1, 'ALL': 1})
        self.assertEqual(len(page.select('canvas')), 2)
        self.assertEqual(page.select_one('.song-center-link')['href'], '/members/1')
        self.assertNotIn('PRIVATE_LYRIC_CANARY', str(page))
        self.assertNotIn('lyrics_text', str(page))
        self.assertNotIn('lyrics', context)
        self.assertNotIn('df', context)
        self.assertFalse(any(isinstance(value, pd.DataFrame) for value in context.values()))
        self.assertIsNone(page.select_one('.song-lyrics'))

    def test_missing_excel_keeps_all_information_pages_working(self):
        for path in ['/', '/members', '/members/1', '/songs', '/songs?sort=asc', '/songs/1', '/songs/2']:
            with self.subTest(path=path):
                self.page(path)
        self.assertEqual(self.contexts[-1]['values'], [])
        self.assertIsNone(self.page('/songs/1').find('canvas'))

    def test_unavailable_sheet_engine_or_analysis_columns_keeps_song_information(self):
        for failure in [ValueError('missing sheet'), ImportError('missing engine'), KeyError('part_member')]:
            with self.subTest(failure=type(failure).__name__):
                with patch.object(app01.pd, 'read_excel', side_effect=failure):
                    page = self.page('/songs/1')
                self.assertEqual(page.select_one('#song-title').get_text(), 'テスト曲')
                self.assertEqual(self.contexts[-1]['types'], [])
                self.assertEqual(self.contexts[-1]['members'], [])

    def test_song_sort_order_is_preserved(self):
        for order, expected in [('asc', ['テスト曲', '新しい曲']), ('desc', ['新しい曲', 'テスト曲'])]:
            page = self.page('/songs?sort=' + order)
            self.assertEqual([x.get_text() for x in page.select('.song-row-title')], expected)

    def test_private_files_and_lyrics_endpoints_are_not_served(self):
        for path in ['/equal_love_lyrics.xlsx', '/static/equal_love_lyrics.xlsx',
                     '/static/../equal_love_lyrics.xlsx', '/private-data/equal_love_lyrics.xlsx',
                     '/equal_love_app01.db', '/app01.py', '/api/lyrics', '/songs/1/lyrics']:
            with self.subTest(path=path):
                self.assertEqual(self.client.get(path).status_code, 404)

    def test_unknown_records_return_404(self):
        for path in ['/members/999999', '/songs/999999']:
            self.assertEqual(self.client.get(path).status_code, 404)

    def test_schedule_route_still_uses_existing_month_navigation(self):
        with patch.object(app01, 'get_schedule', return_value=[]) as schedule:
            self.page('/schedule?year=2026&month=12')
        schedule.assert_called_once_with(2026, 12)
        context = self.contexts[-1]
        self.assertEqual((context['prev_year'], context['prev_month']), (2026, 11))
        self.assertEqual((context['next_year'], context['next_month']), (2027, 1))

    def test_all_existing_members_and_songs_work_without_excel(self):
        database = app01.BASE_DIR / 'equal_love_app01.db'
        app01.app.config['DATABASE'] = database
        with closing(sqlite3.connect(f'{database.as_uri()}?mode=ro', uri=True)) as conn:
            member_ids = conn.execute('SELECT id FROM members').fetchall()
            song_ids = conn.execute('SELECT id FROM songs').fetchall()
        for prefix, rows in [('members', member_ids), ('songs', song_ids)]:
            for (record_id,) in rows:
                with self.subTest(prefix=prefix, record_id=record_id):
                    self.page(f'/{prefix}/{record_id}')

    def test_existing_private_excel_produces_charts_without_sending_lyrics(self):
        workbook = app01.BASE_DIR / 'equal_love_lyrics.xlsx'
        if not workbook.exists():
            self.skipTest('非公開Excelがない環境')
        app01.app.config.update(DATABASE=app01.BASE_DIR / 'equal_love_app01.db', LYRICS_EXCEL=workbook)
        with pd.ExcelFile(workbook) as excel:
            sheets = set(excel.sheet_names)
        with closing(sqlite3.connect(app01.app.config['DATABASE'])) as conn:
            songs = conn.execute('SELECT id, title FROM songs').fetchall()
        matched = [(song_id, title) for song_id, title in songs if title in sheets]
        self.assertTrue(matched)
        for song_id, title in matched:
            page = self.page(f'/songs/{song_id}')
            self.assertEqual(len(page.select('canvas')), 2)
            self.assertNotIn('lyrics', self.contexts[-1])
            frame = pd.read_excel(workbook, sheet_name=title)
            for line in frame['lyrics_text'].dropna():
                if len(str(line)) >= 8:
                    self.assertNotIn(str(line), page.get_text())
                    self.assertNotIn(str(line), str(page))


if __name__ == '__main__':
    unittest.main()
