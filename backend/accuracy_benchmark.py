"""Run from backend/:  python accuracy_benchmark.py openai|groq|ollama   (--check tests reference SQL only)"""
import sys, time
from app.agent.graph import agent
from app.agent.llm import generate_sql
from app.agent.rag import retrieve_schema_context
from app.agent.sql import validate_select_sql
from app.config import get_settings
from app.database import init_database

J = " FROM orders o JOIN customers c ON c.id=o.customer_id "
P = " FROM orders o JOIN products p ON p.id=o.product_id "
CASES = [
 ("How many customers are there?", "SELECT COUNT(*) FROM customers"),
 ("How many products are there?", "SELECT COUNT(*) FROM products"),
 ("How many orders are there?", "SELECT COUNT(*) FROM orders"),
 ("How many orders have status paid?", "SELECT COUNT(*) FROM orders WHERE status='paid'"),
 ("What is the total amount of paid orders?", "SELECT SUM(total_amount) FROM orders WHERE status='paid'"),
 ("What is the average total amount of all orders?", "SELECT AVG(total_amount) FROM orders"),
 ("What is the largest order total amount?", "SELECT MAX(total_amount) FROM orders"),
 ("What is the total quantity across all orders?", "SELECT SUM(quantity) FROM orders"),
 ("List the names of Enterprise customers.", "SELECT name FROM customers WHERE segment='Enterprise'"),
 ("List the names of products in the Analytics category.", "SELECT name FROM products WHERE category='Analytics'"),
 ("List product names with unit price above 400.", "SELECT name FROM products WHERE unit_price>400"),
 ("Show the number of customers per segment.", "SELECT segment, COUNT(*) FROM customers GROUP BY segment"),
 ("Show the number of products per category.", "SELECT category, COUNT(*) FROM products GROUP BY category"),
 ("Show the number of orders per order status.", "SELECT status, COUNT(*) FROM orders GROUP BY status"),
 ("Show the number of payments per payment method.", "SELECT method, COUNT(*) FROM payments GROUP BY method"),
 ("Show total payment amount per payment status.", "SELECT status, SUM(amount) FROM payments GROUP BY status"),
 ("Show the number of customers per region name.", "SELECT r.name, COUNT(*) FROM customers c JOIN regions r ON r.id=c.region_id GROUP BY r.name"),
 ("Show total order amount per customer segment.", "SELECT c.segment, SUM(o.total_amount)"+J+"GROUP BY c.segment"),
 ("Show total quantity ordered per product category.", "SELECT p.category, SUM(o.quantity)"+P+"GROUP BY p.category"),
 ("Show the number of orders per customer name.", "SELECT c.name, COUNT(*)"+J+"GROUP BY c.id, c.name"),
 ("Show total order amount per product name.", "SELECT p.name, SUM(o.total_amount)"+P+"GROUP BY p.id, p.name"),
 ("Which customer name has the highest total order amount?", "SELECT c.name"+J+"GROUP BY c.id, c.name ORDER BY SUM(o.total_amount) DESC LIMIT 1"),
 ("Which product name has the highest total quantity ordered?", "SELECT p.name"+P+"GROUP BY p.id, p.name ORDER BY SUM(o.quantity) DESC LIMIT 1"),
 ("Which product name has the highest margin percent?", "SELECT name FROM products ORDER BY margin_percent DESC LIMIT 1"),
 ("List customer names who signed up before 2025-01-01.", "SELECT name FROM customers WHERE signup_date<'2025-01-01'"),
 ("How many orders were placed on or after 2026-07-01?", "SELECT COUNT(*) FROM orders WHERE order_date>='2026-07-01'"),
 ("How many payments have no payment date?", "SELECT COUNT(*) FROM payments WHERE payment_date IS NULL"),
 ("List sales manager names for regions with more than one customer.", "SELECT r.sales_manager FROM regions r JOIN customers c ON c.region_id=r.id GROUP BY r.id, r.sales_manager HAVING COUNT(*)>1"),
 ("List customer names with at least one cancelled order.", "SELECT DISTINCT c.name"+J+"WHERE o.status='cancelled'"),
 ("What is the average unit price of products per category? Show category and average.", "SELECT category, AVG(unit_price) FROM products GROUP BY category"),
]

OP = " FROM orders o JOIN payments y ON y.order_id=o.id "
CR = " FROM customers c JOIN regions r ON r.id=c.region_id "
ALL = J + "JOIN products p ON p.id=o.product_id JOIN regions r ON r.id=c.region_id "
EXTRA = """
List all region names.|SELECT name FROM regions
How many distinct product categories exist?|SELECT COUNT(DISTINCT category) FROM products
How many distinct customers have placed an order?|SELECT COUNT(DISTINCT customer_id) FROM orders
What is the cheapest product's name?|SELECT name FROM products ORDER BY unit_price LIMIT 1
What is the average margin percent across products?|SELECT AVG(margin_percent) FROM products
What is the difference between the highest and lowest product unit price?|SELECT MAX(unit_price)-MIN(unit_price) FROM products
List the three most expensive product names.|SELECT name FROM products ORDER BY unit_price DESC LIMIT 3
List product names with margin percent between 55 and 65.|SELECT name FROM products WHERE margin_percent BETWEEN 55 AND 65
List product names containing the word Insight.|SELECT name FROM products WHERE name LIKE '%Insight%'
What is the email of the customer Delta Health?|SELECT email FROM customers WHERE name='Delta Health'
Who is the sales manager of the West region?|SELECT sales_manager FROM regions WHERE name='West'
Which customer signed up most recently? Give the name.|SELECT name FROM customers ORDER BY signup_date DESC LIMIT 1
Which customer signed up first? Give the name.|SELECT name FROM customers ORDER BY signup_date LIMIT 1
How many customers signed up during 2025?|SELECT COUNT(*) FROM customers WHERE signup_date BETWEEN '2025-01-01' AND '2025-12-31'
List customer names in the North region.|SELECT c.name"""+"|CR|"+"""WHERE r.name='North'
List customer names that are not in the Enterprise segment.|SELECT name FROM customers WHERE segment<>'Enterprise'
How many orders have a quantity greater than 5?|SELECT COUNT(*) FROM orders WHERE quantity>5
What is the average quantity per order?|SELECT AVG(quantity) FROM orders
What is the smallest order total amount?|SELECT MIN(total_amount) FROM orders
List the IDs of orders with total amount above 5000.|SELECT id FROM orders WHERE total_amount>5000
What is the date of the earliest order?|SELECT MIN(order_date) FROM orders
What is the date of the latest order?|SELECT MAX(order_date) FROM orders
What percentage of all orders are cancelled?|SELECT 100.0*SUM(CASE WHEN status='cancelled' THEN 1 ELSE 0 END)/COUNT(*) FROM orders
"""
EXTRA = EXTRA.replace("|CR|", CR)
MORE = [
 ("Show the number of orders per month of order date, with month as YYYY-MM.", "SELECT strftime('%Y-%m',order_date), COUNT(*) FROM orders GROUP BY 1"),
 ("How many orders were placed in March 2026?", "SELECT COUNT(*) FROM orders WHERE order_date BETWEEN '2026-03-01' AND '2026-03-31'"),
 ("What is the total amount of orders placed between April and June 2026 inclusive?", "SELECT SUM(total_amount) FROM orders WHERE order_date BETWEEN '2026-04-01' AND '2026-06-30'"),
 ("What is the average number of days between order date and payment date for payments that have a payment date?", "SELECT AVG(julianday(y.payment_date)-julianday(o.order_date))"+OP+"WHERE y.payment_date IS NOT NULL"),
 ("How many payments were made in a later calendar month than their order?", "SELECT COUNT(*)"+OP+"WHERE strftime('%Y-%m',y.payment_date)>strftime('%Y-%m',o.order_date)"),
 ("What is the total amount of failed payments?", "SELECT SUM(amount) FROM payments WHERE status='failed'"),
 ("How many payments used the wire method?", "SELECT COUNT(*) FROM payments WHERE method='wire'"),
 ("What is the average payment amount for each payment method?", "SELECT method, AVG(amount) FROM payments GROUP BY method"),
 ("Show payment counts for every combination of method and status.", "SELECT method, status, COUNT(*) FROM payments GROUP BY method, status"),
 ("List order IDs whose payment is pending.", "SELECT order_id FROM payments WHERE status='pending'"),
 ("List customer names that paid at least once by bank_transfer.", "SELECT DISTINCT c.name"+J+"JOIN payments y ON y.order_id=o.id WHERE y.method='bank_transfer' AND y.status='paid'"),
 ("Show the number of distinct payment methods used by each customer name.", "SELECT c.name, COUNT(DISTINCT y.method)"+J+"JOIN payments y ON y.order_id=o.id GROUP BY c.id"),
 ("Show the average order total amount per region name.", "SELECT r.name, AVG(o.total_amount)"+ALL+"GROUP BY r.name"),
 ("Show the number of orders per sales manager.", "SELECT r.sales_manager, COUNT(*)"+ALL+"GROUP BY r.id"),
 ("Show the total quantity ordered for each region name and product category.", "SELECT r.name, p.category, SUM(o.quantity)"+ALL+"GROUP BY r.name, p.category"),
 ("How many distinct products has each customer segment ordered?", "SELECT c.segment, COUNT(DISTINCT o.product_id)"+J+"GROUP BY c.segment"),
 ("List product names ordered by customers in the South region.", "SELECT DISTINCT p.name"+ALL+"WHERE r.name='South'"),
 ("How many products has no Startup customer ever ordered?", "SELECT COUNT(*) FROM products WHERE id NOT IN (SELECT o.product_id"+J+"WHERE c.segment='Startup')"),
 ("List customer names that have ordered both Analytics and Security products.", "SELECT c.name"+ALL+"WHERE p.category IN ('Analytics','Security') GROUP BY c.id HAVING COUNT(DISTINCT p.category)=2"),
 ("List customer names that have never ordered an AI category product.", "SELECT name FROM customers WHERE id NOT IN (SELECT o.customer_id"+P.replace(" FROM orders o"," FROM orders o")+"WHERE p.category='AI')"),
 ("List customer names with more than 7 orders.", "SELECT c.name"+J+"GROUP BY c.id HAVING COUNT(*)>7"),
 ("List product names whose total ordered quantity exceeds 40.", "SELECT p.name"+P+"GROUP BY p.id HAVING SUM(o.quantity)>40"),
 ("List order IDs with a total amount above the average order total.", "SELECT id FROM orders WHERE total_amount>(SELECT AVG(total_amount) FROM orders)"),
 ("List product names priced above the average product unit price.", "SELECT name FROM products WHERE unit_price>(SELECT AVG(unit_price) FROM products)"),
 ("For each product category, give the name of its most expensive product along with the category.", "SELECT category, name FROM products p WHERE unit_price=(SELECT MAX(unit_price) FROM products q WHERE q.category=p.category)"),
 ("For each customer name, show the date of their most recent order.", "SELECT c.name, MAX(o.order_date)"+J+"GROUP BY c.id"),
 ("For each customer name, show their largest single order amount.", "SELECT c.name, MAX(o.total_amount)"+J+"GROUP BY c.id"),
 ("For each product name, show how many distinct customers ordered it.", "SELECT p.name, COUNT(DISTINCT o.customer_id)"+P+"GROUP BY p.id"),
 ("What percentage of the total order amount comes from Enterprise customers?", "SELECT 100.0*SUM(CASE WHEN c.segment='Enterprise' THEN o.total_amount ELSE 0 END)/SUM(o.total_amount)"+J),
 ("Estimate total profit from paid orders as order total times product margin percent.", "SELECT SUM(o.total_amount*p.margin_percent/100)"+P+"WHERE o.status='paid'"),
 ("How many orders have a total amount different from quantity times the product unit price?", "SELECT COUNT(*)"+P+"WHERE ABS(o.total_amount-o.quantity*p.unit_price)>0.01"),
 ("Label products as premium if unit price is at least 400, otherwise standard, and count each label.", "SELECT CASE WHEN unit_price>=400 THEN 'premium' ELSE 'standard' END, COUNT(*) FROM products GROUP BY 1"),
 ("Which month, as YYYY-MM, had the highest total order amount?", "SELECT strftime('%Y-%m',order_date) FROM orders GROUP BY 1 ORDER BY SUM(total_amount) DESC LIMIT 1"),
 ("Which region name has the lowest total order amount?", "SELECT r.name"+ALL+"GROUP BY r.id ORDER BY SUM(o.total_amount) LIMIT 1"),
 ("List the top 3 customer names by total quantity ordered.", "SELECT c.name"+J+"GROUP BY c.id ORDER BY SUM(o.quantity) DESC LIMIT 3"),
 ("Which product name has the most cancelled order value?", "SELECT p.name"+P+"WHERE o.status='cancelled' GROUP BY p.id ORDER BY SUM(o.total_amount) DESC LIMIT 1"),
 ("Show each customer segment with its number of customers who have at least one pending order.", "SELECT c.segment, COUNT(DISTINCT c.id)"+J+"WHERE o.status='pending' GROUP BY c.segment"),
 ("Show each order status with its smallest and largest order total.", "SELECT status, MIN(total_amount), MAX(total_amount) FROM orders GROUP BY status"),
 ("List region names that have exactly two customers.", "SELECT r.name"+CR+"GROUP BY r.id HAVING COUNT(*)=2"),
 ("What is the second highest product margin percent?", "SELECT margin_percent FROM products ORDER BY margin_percent DESC LIMIT 1 OFFSET 1"),
 ("List pairs of customer names that are in the same region, each pair once.", "SELECT a.name AS first_name, b.name AS second_name FROM customers a JOIN customers b ON a.region_id=b.region_id AND a.id<b.id"),
]
CASES += [tuple(l.split("|", 1)) for l in EXTRA.strip().splitlines()]
CASES += MORE

CASES += [
 ("How many characters long is the longest customer name?", "SELECT MAX(LENGTH(name)) FROM customers"),
 ("List the email domains of customers, meaning the text after the @ sign.", "SELECT SUBSTR(email, INSTR(email,'@')+1) FROM customers"),
 ("What is the total list price of buying one of every product?", "SELECT SUM(unit_price) FROM products"),
 ("How many orders were placed on a Saturday or Sunday?", "SELECT COUNT(*) FROM orders WHERE strftime('%w',order_date) IN ('0','6')"),
 ("Show each product category with the difference between its highest and lowest unit price.", "SELECT category, MAX(unit_price)-MIN(unit_price) FROM products GROUP BY category"),
 ("How many customers have at least one order in every status: paid, pending and cancelled?", "SELECT COUNT(*) FROM (SELECT customer_id FROM orders GROUP BY customer_id HAVING COUNT(DISTINCT status)=3)"),
]

def run(sql):
    v = validate_select_sql(sql, get_settings().query_row_limit, dialect=agent.engine.dialect.name)
    if not v.ok: return None
    r = agent.execute_sql({"final_sql": v.sql})
    if r["status"] != "completed": return None
    # Ignores column names, column order and row order.
    norm = lambda x: str(round(float(x), 2)) if isinstance(x, (int, float)) else str(x)
    return sorted(sorted(norm(row[c]) for c in r["columns"]) for row in r["rows"])

def main(provider):
    init_database()
    if provider == "--check":
        bad = [q for q, s in CASES if not run(s)]
        print(f"{len(CASES)-len(bad)}/{len(CASES)} reference queries return rows", bad); return
    ok, times = 0, []
    for q, ref in CASES:
        time.sleep(8)  # stay under free-tier token limits
        for attempt in range(4):
          start = time.perf_counter()
          try:
            ctx = retrieve_schema_context(q, agent.engine)
            g = generate_sql(q, ctx, "No history.", {"turns": [], "last_sql": None, "last_question": None}, get_settings(), provider=provider)
            called, sql, err = g.get("provider") == provider, g.get("sql"), g.get("error")
          except Exception as exc:
            called, sql, err = False, None, str(exc)
          if "429" not in str(err): break
          time.sleep(30)  # retry rate-limited calls
        times.append(time.perf_counter() - start)
        good = bool(called and sql and run(sql) == run(ref)); ok += good
        print("PASS" if good else "FAIL", q, "" if good else (err or sql))
    print(f"\nAccuracy: {ok}/{len(CASES)} = {100*ok/len(CASES):.1f}% | median generation time: {sorted(times)[len(times)//2]:.2f}s")

if __name__ == "__main__":
    main(sys.argv[1])