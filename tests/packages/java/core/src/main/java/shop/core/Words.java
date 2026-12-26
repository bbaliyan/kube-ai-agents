package shop.core;
import org.apache.commons.text.WordUtils;
public final class Words { private Words() {} public static String title(String text) { return WordUtils.capitalizeFully(text); } }
