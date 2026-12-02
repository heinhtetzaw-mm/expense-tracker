import unittest
from urllib.parse import parse_qs, urlsplit
from html.parser import HTMLParser
import test_ownership


class Links(HTMLParser):
    def __init__(self):
        super().__init__()
        self.active = []
    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == 'a' and attrs.get('aria-current') == 'page':
            self.active.append(attrs['href'])


class PageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        test_ownership.OwnershipTests.setUpClass.__func__(cls)
    setUp = test_ownership.OwnershipTests.setUp
    account = test_ownership.OwnershipTests.account
    query = test_ownership.OwnershipTests.query
    add = test_ownership.OwnershipTests.add
    context = test_ownership.OwnershipTests.context

    def test_sidebar_has_real_pages_and_correct_active_state(self):
        for path, active in [('/', '/'), ('/expenses', '/expenses'), ('/budgets', '/budgets'), ('/add', '/expenses')]:
            response = self.a.get(path)
            self.assertEqual(response.status_code, 200)
            links = Links(); links.feed(response.data.decode())
            self.assertEqual(links.active, [active, active])
            self.assertNotIn(b'href="/#overview"', response.data)
            self.assertNotIn(b'href="/#expenses"', response.data)
        self.assertIn(b'action="/add"', self.a.get('/add').data)
        self.assertNotIn(b'action="/add"', self.a.get('/').data)

    def test_overview_limits_recent_entries_but_history_and_totals_are_complete(self):
        for day in range(1, 9):
            self.add(self.a, amount='100', date=f'2026-12-{day:02d}', note=f'Entry {day}')
        self.add(self.b, amount='9999', note='Private Bob record')
        overview = self.context(self.a, '/?year=2026&month=12')
        history = self.context(self.a, '/expenses')
        self.assertEqual(len(overview['expenses']), 5)
        self.assertEqual([row['note'] for row in overview['expenses']], ['Entry 8', 'Entry 7', 'Entry 6', 'Entry 5', 'Entry 4'])
        self.assertEqual(len(history['expenses']), 8)
        self.assertEqual(overview['total_all'], 800)
        self.assertEqual(overview['total_month'], 800)
        self.assertNotIn(b'Private Bob record', self.a.get('/expenses').data)

    def test_history_combines_month_category_and_literal_note_search(self):
        self.add(self.a, note='Lunch 10% discount')
        self.add(self.a, note='Lunch regular')
        self.add(self.a, category='Other', note='Lunch 10% discount')
        self.add(self.a, date='2026-11-02', note='Lunch 10% discount')
        context = self.context(self.a, '/expenses?year=2026&month=12&month_filter=selected&category=Food&q=10%25')
        self.assertEqual(len(context['expenses']), 1)
        self.assertEqual(context['expenses'][0]['note'], 'Lunch 10% discount')
        self.assertEqual(self.a.get('/expenses?month=13').status_code, 400)
        self.assertEqual(self.a.get('/expenses?q=' + 'a'*201).status_code, 400)

    def test_add_edit_delete_return_to_filtered_history(self):
        filters = dict(return_year='2026', return_month='12', return_month_filter='selected', return_category='Food', return_q='Lunch')
        data = dict(amount='850', category='Food', date='2026-12-02', note='Lunch')
        added = self.a.post('/add', data={**data, **filters, 'return_to': 'https://example.com'})
        self.assert_return(added, filters)
        item = self.query('SELECT MAX(id) AS id FROM expenses')[0]['id']
        from urllib.parse import urlencode
        edit = self.a.get(f'/edit/{item}?' + urlencode(filters))
        self.assertEqual(edit.status_code, 200)
        self.assertIn(b'name="return_q" value="Lunch"', edit.data)
        saved = self.a.post(f'/edit/{item}', data={**data, **filters, 'amount': '900'})
        self.assert_return(saved, filters)
        deleted = self.a.post(f'/delete/{item}', data=filters)
        self.assert_return(deleted, filters)
        result = self.a.get(deleted.location)
        self.assertIn(b'Expense deleted', result.data)

    def assert_return(self, response, filters):
        self.assertEqual(response.status_code, 302)
        target = urlsplit(response.location)
        self.assertEqual(target.path, '/expenses')
        self.assertEqual(target.netloc, '')
        self.assertEqual(parse_qs(target.query), {key.removeprefix('return_'): [value] for key, value in filters.items()})

    def test_validation_preserves_form_and_does_not_change_saved_records(self):
        data = dict(amount='-1', category='Food', date='2026-12-02', note='Keep my note')
        response = self.a.post('/add', data=data)
        self.assertEqual(response.status_code, 400)
        self.assertIn(b'Keep my note', response.data)
        self.assertEqual(self.query('SELECT * FROM expenses'), [])
        item = self.add(self.a)
        response = self.a.post(f'/edit/{item}', data=data)
        self.assertEqual(response.status_code, 400)
        self.assertIn(b'value="-1"', response.data)
        self.assertEqual(self.query('SELECT amount FROM expenses WHERE id = ?', (item,))[0]['amount'], 850)

    def test_new_pages_require_login_and_unknown_expenses_stay_private(self):
        anon = self.module.app.test_client()
        for path in ['/expenses', '/add']:
            self.assertEqual(anon.get(path).location, '/login')
        item = self.add(self.a)
        self.assertEqual(self.b.post(f'/edit/{item}', data={'amount': '-1'}).status_code, 404)
        self.assertEqual(self.b.post(f'/delete/{item}').status_code, 404)


if __name__ == '__main__':
    unittest.main()
