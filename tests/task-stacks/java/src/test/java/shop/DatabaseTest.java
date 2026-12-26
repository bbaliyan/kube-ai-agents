package shop;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertTrue;

import java.sql.DriverManager;
import org.junit.jupiter.api.Test;

class DatabaseTest {
    @Test
    void keepsARow() throws Exception {
        var url = "jdbc:postgresql://" + System.getenv("PGHOST") + ":" + System.getenv("PGPORT") + "/postgres";
        try (var connection = DriverManager.getConnection(url, System.getenv("PGUSER"), "");
                var statement = connection.createStatement()) {
            statement.execute("CREATE TABLE cart (price int)");
            statement.execute("INSERT INTO cart VALUES (1), (2)");
            var total = statement.executeQuery("SELECT sum(price) FROM cart");
            assertTrue(total.next());
            assertEquals(3, total.getInt(1));
        }
    }
}
