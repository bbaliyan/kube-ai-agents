package shop.core;
import static org.junit.jupiter.api.Assertions.assertEquals;
import java.net.InetAddress; import java.net.ServerSocket; import java.net.Socket;
import org.junit.jupiter.api.Test;
class WordsTest {
  @Test void titleOverLoopback() throws Exception {
    try (ServerSocket server = new ServerSocket(0, 1, InetAddress.getLoopbackAddress());
         Socket client = new Socket(InetAddress.getLoopbackAddress(), server.getLocalPort())) { assertEquals("A B", Words.title("a b")); }
  }
}
