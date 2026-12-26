package shop;

import static org.junit.jupiter.api.Assertions.assertEquals;

import java.io.File;
import java.nio.file.Files;
import org.junit.jupiter.api.Test;

class WorkspaceTest {
    @Test
    void usesTheDirectoriesOfTheEnvironment() throws Exception {
        assertEquals(new File(System.getenv("HOME")), new File(System.getProperty("user.home")));
        Files.delete(Files.createTempFile("shop", null));
    }
}
