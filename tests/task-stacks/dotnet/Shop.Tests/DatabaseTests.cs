using System;
using Npgsql;
using Xunit;

public class DatabaseTests
{
    [Fact]
    public void KeepsARow()
    {
        string Setting(string name) => Environment.GetEnvironmentVariable(name)!;
        using var source = NpgsqlDataSource.Create(
            $"Host={Setting("PGHOST")};Port={Setting("PGPORT")};Username={Setting("PGUSER")};Database=postgres");
        using (var insert = source.CreateCommand("CREATE TABLE cart (price int); INSERT INTO cart VALUES (1), (2)"))
        {
            insert.ExecuteNonQuery();
        }
        using var total = source.CreateCommand("SELECT sum(price) FROM cart");
        Assert.Equal(3L, total.ExecuteScalar());
    }
}
