SELECT
    s.session_id AS [Id],
    DB_NAME(s.database_id) AS [Database],
    s.login_name AS [User],
    s.status AS [State],
    q.text AS [Query]
FROM sys.dm_exec_sessions s
LEFT JOIN sys.dm_exec_requests r ON s.session_id = r.session_id
OUTER APPLY sys.dm_exec_sql_text(r.sql_handle) q
WHERE (:database: = '%%' OR DB_NAME(s.database_id) = :database:) AND s.session_id <> @@SPID;