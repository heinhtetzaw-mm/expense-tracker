import unittest
from flask import template_rendered
import test_ownership


class BudgetTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        test_ownership.OwnershipTests.setUpClass.__func__(cls)

    setUp = test_ownership.OwnershipTests.setUp
    account = test_ownership.OwnershipTests.account
    query = test_ownership.OwnershipTests.query
    add = test_ownership.OwnershipTests.add
    context = test_ownership.OwnershipTests.context

    def save(self, client, year='2026', month='12', **values):
        self.assertEqual(client.get('/budgets').status_code, 200)
        with client.session_transaction() as session:
            token = session['budget_csrf']
        return client.post('/budgets', data=dict(year=year, month=month, csrf_token=token, **values))

    def budget_context(self, client, year=2026, month=12):
        return self.context(client, f'/budgets?year={year}&month={month}')

    def test_create_update_clear_and_month_independence(self):
        self.assertEqual(self.save(self.a, monthly='10000', Food='3000').status_code, 302)
        self.assertEqual(len(self.query('SELECT * FROM budgets')), 2)
        self.assertEqual(self.save(self.a, monthly='12000', Food='4000').status_code, 302)
        self.assertEqual(len(self.query('SELECT * FROM budgets')), 2)
        self.save(self.a, month='11', monthly='8000')
        self.assertEqual(self.budget_context(self.a)['monthly_budget']['amount'], 12000)
        self.assertEqual(self.budget_context(self.a, month=11)['monthly_budget']['amount'], 8000)
        self.save(self.a, monthly='', Food='')
        self.assertIsNone(self.budget_context(self.a)['monthly_budget']['amount'])
        self.assertEqual(self.budget_context(self.a, month=11)['monthly_budget']['amount'], 8000)

    def test_two_accounts_have_independent_limits_and_balances(self):
        self.save(self.a, monthly='10000', Food='1000')
        bob_id = self.query("SELECT id FROM users WHERE username = 'bob'")[0]['id']
        self.save(self.a, monthly='10000', Food='1000', user_id=str(bob_id))
        self.save(self.b, monthly='2000', Food='500')
        self.add(self.a, amount='850')
        self.add(self.b, amount='1500', note='Bob expense')
        a = self.budget_context(self.a)
        b = self.budget_context(self.b)
        self.assertEqual(a['monthly_budget']['remaining'], 9150)
        self.assertEqual(b['monthly_budget']['remaining'], 500)
        self.assertEqual(a['category_budgets'][0]['remaining'], 150)
        self.assertEqual(b['category_budgets'][0]['remaining'], -1000)
        self.save(self.b)
        self.assertEqual(self.budget_context(self.a)['monthly_budget']['amount'], 10000)

    def test_balances_follow_expense_add_edit_and_delete(self):
        self.save(self.a, monthly='1000', Food='1000', Transport='500')
        item = self.add(self.a, amount='800')
        snapshot = self.budget_context(self.a)['monthly_budget']
        self.assertEqual((snapshot['remaining'], snapshot['status']), (200, 'near'))
        self.a.post(f'/edit/{item}', data=dict(amount='1200', category='Transport', date='2026-12-02', note='Changed'))
        context = self.budget_context(self.a)
        snapshot = context['monthly_budget']
        self.assertEqual((snapshot['remaining'], snapshot['status'], snapshot['progress']), (-200, 'over', 100))
        self.assertEqual(context['category_budgets'][0]['spent'], 0)
        self.assertEqual(context['category_budgets'][1]['spent'], 1200)
        self.a.post(f'/delete/{item}')
        self.assertEqual(self.budget_context(self.a)['monthly_budget']['remaining'], 1000)

    def test_invalid_values_do_not_partially_save_and_preserve_form_input(self):
        self.save(self.a, monthly='10000', Food='2000')
        for invalid in ['-1', '0', '1.5', 'NaN', 'Infinity', 'abc', '1000000000000']:
            with self.subTest(invalid=invalid):
                response = self.save(self.a, monthly='9000', Food=invalid)
                self.assertEqual(response.status_code, 400)
                self.assertIn(b'value="9000"', response.data)
                context = self.budget_context(self.a)
                self.assertEqual(context['monthly_budget']['amount'], 10000)
                self.assertEqual(context['category_budgets'][0]['amount'], 2000)

    def test_dashboard_summary_matches_selected_month_and_ignores_category_filter(self):
        self.save(self.a, monthly='10000', Food='500')
        self.add(self.a, amount='850')
        self.add(self.a, amount='200', category='Transport')
        self.add(self.a, amount='300', date='2026-11-02')
        self.add(self.b, amount='9999')
        context = self.context(self.a, '/?year=2026&month=12&category=Food&month_filter=selected')
        self.assertEqual(context['monthly_budget']['spent'], 1050)
        self.assertEqual(context['monthly_budget']['remaining'], 8950)
        self.assertEqual(len(context['expenses']), 1)
        self.assertIsNone(self.context(self.a, '/?year=2026&month=11')['monthly_budget']['amount'])

    def test_unset_and_exact_limit_and_independent_category_limits(self):
        context = self.budget_context(self.a)
        self.assertIsNone(context['monthly_budget']['remaining'])
        self.save(self.a, Food='850')
        self.add(self.a, amount='850')
        context = self.budget_context(self.a)
        self.assertIsNone(context['monthly_budget']['amount'])
        self.assertEqual(context['category_budgets'][0]['status'], 'reached')
        self.save(self.a, monthly='100', Food='850')
        self.assertEqual(self.budget_context(self.a)['monthly_budget']['remaining'], -750)

    def test_authentication_csrf_and_invalid_months(self):
        anon = self.module.app.test_client()
        self.assertEqual(anon.get('/budgets').location, '/login')
        self.assertEqual(anon.post('/budgets').location, '/login')
        self.assertEqual(self.a.post('/budgets', data=dict(year=2026, month=12, monthly=1000)).status_code, 400)
        self.assertEqual(self.a.post('/budgets', data=dict(year=2026, month=12, monthly=1000, csrf_token='wrong')).status_code, 400)
        self.assertEqual(self.a.post('/budgets', data=dict(year=2026, month=12, csrf_token='不正')).status_code, 400)
        for query in ['year=abc', 'month=0', 'month=13', 'year=0', 'year=10000']:
            self.assertEqual(self.a.get('/budgets?' + query).status_code, 400)
        self.assertEqual(self.query('SELECT * FROM budgets'), [])

    def test_restart_preserves_budgets_and_expenses(self):
        item = self.add(self.a)
        self.save(self.a, monthly='10000')
        self.module.init_db()
        self.module.init_db()
        self.assertEqual(self.budget_context(self.a)['monthly_budget']['remaining'], 9150)
        self.assertEqual(self.query('SELECT id FROM expenses')[0]['id'], item)


if __name__ == '__main__':
    unittest.main()
