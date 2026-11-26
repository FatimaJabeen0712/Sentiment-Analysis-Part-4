"""Part 4 - Automated Product Video Scheduling and YouTube Publishing.

Accounts -> projects and product images -> video uploads (Cloudflare R2 or local disk) ->
schedule -> background worker -> YouTube upload -> dashboard. Every external call (Google, R2)
sits behind a small interface so the whole flow is tested offline.
"""
