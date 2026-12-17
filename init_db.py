def init_tables(conn):
    """Create support ticket tables and B-Tree indexes idempotently."""
    with conn.cursor() as cursor:
        cursor.execute("CREATE SCHEMA IF NOT EXISTS public;")
        cursor.execute("SET search_path TO public;")

        cursor.execute("""
            CREATE TABLE IF NOT EXISTS st_users (
                id INT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
                username TEXT UNIQUE NOT NULL,
                hashed_pass TEXT NOT NULL,
                role TEXT NOT NULL DEFAULT 'customer' CHECK (role IN ('customer', 'agent'))
            );
        """)

        cursor.execute("""
            CREATE TABLE IF NOT EXISTS st_tickets (
                id INT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
                user_id INT NOT NULL REFERENCES st_users(id) ON DELETE CASCADE,
                title TEXT NOT NULL,
                description TEXT NOT NULL,
                priority TEXT NOT NULL DEFAULT 'medium' CHECK (priority IN ('low', 'medium', 'high')),
                status TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'in_progress', 'resolved')),
                created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
            );
        """)

        cursor.execute("""
            CREATE TABLE IF NOT EXISTS st_comments (
                id INT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
                ticket_id INT NOT NULL REFERENCES st_tickets(id) ON DELETE CASCADE,
                author_id INT NOT NULL REFERENCES st_users(id) ON DELETE CASCADE,
                body TEXT NOT NULL,
                created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
            );
        """)

        cursor.execute(
            "CREATE INDEX IF NOT EXISTS idx_st_tickets_user_id ON st_tickets(user_id);"
        )
        cursor.execute(
            "CREATE INDEX IF NOT EXISTS idx_st_tickets_status ON st_tickets(status);"
        )
        cursor.execute(
            "CREATE INDEX IF NOT EXISTS idx_st_comments_ticket_id ON st_comments(ticket_id);"
        )

    conn.commit()
