import ast
from html.parser import HTMLParser
from pathlib import Path
from string import Formatter
import unittest
from urllib.parse import parse_qs, urlsplit

from jinja2 import nodes
import test_ownership
from translations import LANGUAGES, MESSAGES


class Fields(HTMLParser):
    def __init__(self):
        super().__init__()
        self.fields = []
        self.html_language = None
    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == 'html': self.html_language = attrs.get('lang')
        if tag in {'input', 'select', 'option'}: self.fields.append((tag, attrs))


class LanguageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        test_ownership.OwnershipTests.setUpClass.__func__(cls)
    setUp = test_ownership.OwnershipTests.setUp
    account = test_ownership.OwnershipTests.account
    query = test_ownership.OwnershipTests.query
    add = test_ownership.OwnershipTests.add
    context = test_ownership.OwnershipTests.context

    def switch(self, client, code, return_to='/'):
        client.get('/login')
        with client.session_transaction() as session: token = session['language_csrf']
        return client.post('/language', data=dict(language=code, csrf_token=token, return_to=return_to))

    def test_all_five_languages_render_all_pages_and_preserve_account_data(self):
        item = self.add(self.a, note='Original English note မြန်မာ 日本語')
        for code in LANGUAGES:
            self.assertEqual(self.switch(self.a, code).status_code, 302)
            for path, label in [('/', 'Overview'), ('/expenses', 'Expense history'), ('/add', 'Save expense'), ('/budgets', 'Save budgets'), (f'/edit/{item}', 'Save changes'), ('/login', 'Welcome back.'), ('/register', 'Create account')]:
                with self.subTest(language=code, path=path):
                    response = self.a.get(path)
                    self.assertEqual(response.status_code, 200)
                    html = response.data.decode()
                    parsed = Fields(); parsed.feed(html)
                    self.assertEqual(parsed.html_language, 'zh-Hans' if code == 'zh' else code)
                    self.assertIn(MESSAGES[code][label], html)
            self.assertIn('Original English note မြန်မာ 日本語', self.a.get('/expenses').data.decode())
        self.assertEqual(self.query('SELECT category FROM expenses')[0]['category'], 'Food')

    def test_language_is_available_before_login_and_survives_login_and_logout(self):
        client = self.module.app.test_client()
        self.switch(client, 'ja', '/login')
        self.assertIn(MESSAGES['ja']['Welcome back.'], client.get('/login').data.decode())
        client.post('/login', data=dict(username='alice', password='test-password-123'))
        self.assertIn(MESSAGES['ja']['Overview'], client.get('/').data.decode())
        client.post('/logout')
        self.assertIn(MESSAGES['ja']['Welcome back.'], client.get('/login').data.decode())

    def test_category_option_values_and_budget_field_names_never_translate(self):
        for code in ['ja', 'zh', 'ko', 'my']:
            self.switch(self.a, code)
            for path in ['/add', '/expenses']:
                fields = Fields(); fields.feed(self.a.get(path).data.decode())
                values = [attrs.get('value') for tag, attrs in fields.fields if tag == 'option']
                for category in ['Food', 'Transport', 'Shopping', 'Other']:
                    self.assertIn(category, values)
            fields = Fields(); fields.feed(self.a.get('/budgets').data.decode())
            names = [attrs.get('name') for tag, attrs in fields.fields if tag == 'input']
            for field in ['monthly', 'Food', 'Transport', 'Shopping', 'Other']:
                self.assertIn(field, names)

    def test_localized_saving_budget_and_validation_messages(self):
        for code in ['ja', 'zh', 'ko', 'my']:
            self.switch(self.a, code)
            response = self.a.post('/add', data=dict(amount='850', category='Food', date='2026-12-02', note='Untranslated note'), follow_redirects=True)
            self.assertIn(MESSAGES[code]['Expense added ✅'], response.data.decode())
            invalid = self.a.post('/add', data=dict(amount='-1', category='Food', date='2026-12-02'))
            self.assertEqual(invalid.status_code, 400)
            self.assertIn(MESSAGES[code]['Amount must be a positive whole number.'], invalid.data.decode())
            self.a.get('/budgets')
            with self.a.session_transaction() as session: token = session['budget_csrf']
            response = self.a.post('/budgets', data=dict(year=2026, month=12, monthly='10000', Food='2000', csrf_token=token), follow_redirects=True)
            self.assertIn(MESSAGES[code]['Budgets saved.'], response.data.decode())
            self.assertIn(MESSAGES[code]['Food'], response.data.decode())
            self.assertEqual(self.query("SELECT amount FROM budgets WHERE category = 'Food'")[0]['amount'], 2000)

    def test_switch_preserves_filters_without_external_redirects(self):
        target='/expenses?year=2026&month=12&month_filter=selected&category=Food&q=Lunch'
        response=self.switch(self.a, 'ko', target)
        self.assertEqual(response.location, target)
        self.assertIn('Max-Age=31536000', response.headers['Set-Cookie'])
        for target in ['https://example.com', '//example.com', '/logout', 'http://[invalid']:
            self.assertEqual(self.switch(self.a, 'ja', target).location, '/')
        response=self.switch(self.a, 'ja', '/edit/123?return_category=Food')
        self.assertEqual(response.location, '/edit/123?return_category=Food')

    def test_unknown_language_missing_csrf_and_unsupported_cookie(self):
        self.assertEqual(self.a.post('/language', data=dict(language='ja')).status_code, 400)
        self.assertEqual(self.switch(self.a, 'xx').status_code, 400)
        self.a.set_cookie('language', 'xx')
        self.assertIn(b'<html lang="en">', self.a.get('/').data)

    def test_catalogs_cover_templates_server_strings_and_format_parameters(self):
        for code in LANGUAGES:
            self.assertEqual(set(MESSAGES[code]), set(MESSAGES['en']))
            for key, value in MESSAGES[code].items():
                self.assertTrue(value.strip())
                expected = {name for _, name, _, _ in Formatter().parse(key) if name}
                actual = {name for _, name, _, _ in Formatter().parse(value) if name}
                self.assertEqual(actual, expected, (code, key))
        root = Path(__file__).resolve().parents[1]
        for path in (root/'templates').glob('*.html'):
            tree = self.module.app.jinja_env.parse(path.read_text())
            for call in tree.find_all(nodes.Call):
                if isinstance(call.node, nodes.Name) and call.node.name == '_' and call.args and isinstance(call.args[0], nodes.Const):
                    self.assertIn(call.args[0].value, MESSAGES['en'], str(path))
        for node in ast.walk(ast.parse((root/'app.py').read_text())):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == 'translate' and node.args and isinstance(node.args[0], ast.Constant):
                self.assertIn(node.args[0].value, MESSAGES['en'])

    def test_language_choice_does_not_bypass_ownership_and_errors_are_localized(self):
        item=self.add(self.a)
        self.switch(self.b, 'my')
        response=self.b.get(f'/edit/{item}')
        self.assertEqual(response.status_code,404)
        self.assertIn(MESSAGES['my']['Page not found'],response.data.decode())
        self.assertEqual(self.b.post(f'/delete/{item}').status_code,404)
        self.assertNotIn(b'Alice lunch',self.b.get('/expenses').data)
        invalid=self.b.get('/budgets?month=13')
        self.assertEqual(invalid.status_code,400)
        self.assertIn(MESSAGES['my']['Enter a valid year and month.'],invalid.data.decode())


if __name__ == '__main__':
    unittest.main()
