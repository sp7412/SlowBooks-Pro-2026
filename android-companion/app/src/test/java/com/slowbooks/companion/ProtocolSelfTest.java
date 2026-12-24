package com.slowbooks.companion;

import java.io.*;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.util.Arrays;

public final class ProtocolSelfTest {
    private static int passed;
    private static void check(boolean condition) {
        if(!condition)throw new AssertionError("Check "+(passed+1)+" failed");
        passed++;
    }
    interface Throwing {void run()throws Exception;}
    private static void reject(Throwing f)throws Exception{
        try{f.run();throw new AssertionError("Unexpectedly accepted input");}
        catch(IllegalArgumentException|IOException expected){passed++;}
    }
    public static void main(String[] args)throws Exception {
        passed=0;
        check(Protocol.origin(" https://books.example.com:8443/ ").equals("https://books.example.com:8443"));
        check(Protocol.origin("https://192.0.2.1").equals("https://192.0.2.1"));
        for(String bad:new String[]{"http://books.example.com","https://user:pass@books.example.com",
                "https://books.example.com/path","https://books.example.com?token=x",
                "https://books.example.com#abc","//books.example.com","https://books.example.com:0",
                "https://books.example.com:65536","https://books.example.com:","https://books.example.com\nX-Foo: x"})reject(()->Protocol.origin(bad));
        check(Protocol.company("Farm 2026.db").equals("Farm 2026.db"));
        check(Protocol.company("").isEmpty());
        for(String bad:new String[]{"../farm.db","a/b.db","a\\b.db","a.txt","farm..db","a\nb.db","a.db\r\nX: test"})
            reject(()->Protocol.company(bad));
        String fake="sbp_"+"A".repeat(43);
        check(Protocol.token(fake).equals(fake));
        reject(()->Protocol.token("not-a-token"));
        reject(()->Protocol.token(fake+"\r\nX-Foo: x"));
        reject(()->Protocol.token("sbp_"+"B".repeat(42)));
        check(Protocol.servedMatches("farm.db","farm.db"));
        check(!Protocol.servedMatches("farm.db","other.db"));
        check(!Protocol.servedMatches("farm.db",null));
        check(Protocol.servedMatches("",""));
        check(!Protocol.servedMatches("",null));
        check(Protocol.validTime(100,100));
        check(Protocol.validTime(100,99+Protocol.LOCAL_LIFETIME_MS));
        check(!Protocol.validTime(100,100+Protocol.LOCAL_LIFETIME_MS));
        check(!Protocol.validTime(100,99));
        check(!Protocol.validTime(0,100));
        check(Protocol.RecordType.BANK_ENTRY.lookupPath(42).equals("/api/banking/entries/42"));
        check(Protocol.RecordType.BILL_PAYMENT.lookupPath(42).equals("/api/bill-payments/42"));
        check(Protocol.RecordType.PAYMENT.lookupPath(42).equals("/api/payments/42"));
        check(Protocol.RecordType.INVOICE.lookupPath(42).equals("/api/invoices/42"));
        check(Protocol.RecordType.BILL.lookupPath(42).equals("/api/bills/42"));
        check(Protocol.RecordType.BANK_ENTRY.attachmentPath(42).equals("/api/attachments/bank_entry/42"));
        reject(()->Protocol.RecordType.BILL.attachmentPath(0));
        reject(()->Protocol.RecordType.PAYMENT.lookupPath(-1));
        byte[] jpeg={(byte)255,(byte)216,(byte)255,1,2,3};
        byte[] png={(byte)137,'P','N','G',13,10,26,10};
        check(Protocol.sniff(jpeg).equals("image/jpeg"));
        check(Protocol.sniff(png).equals("image/png"));
        check(Protocol.sniff("RIFF0000WEBP".getBytes(StandardCharsets.US_ASCII)).equals("image/webp"));
        reject(()->Protocol.sniff("<script>".getBytes(StandardCharsets.UTF_8)));
        reject(()->Protocol.sniff(new byte[]{1}));
        ByteArrayOutputStream out=new ByteArrayOutputStream();
        check(Protocol.copy(new ByteArrayInputStream(jpeg),out,jpeg.length)==jpeg.length);
        check(Arrays.equals(jpeg,out.toByteArray()));
        reject(()->Protocol.copy(new ByteArrayInputStream(jpeg),new ByteArrayOutputStream(),jpeg.length-1));
        String filename=Protocol.filename("image/jpeg");
        check(filename.startsWith("mobile-")&&filename.endsWith(".jpg"));
        reject(()->Protocol.filename("text/html"));
        String boundary="slowbooks-test";
        byte[] prefix=Protocol.multipartPrefix(boundary,filename,"image/jpeg"), suffix=Protocol.multipartSuffix(boundary);
        check(new String(prefix,StandardCharsets.US_ASCII).contains("name=\"file\"; filename=\""+filename+"\""));
        check(new String(prefix,StandardCharsets.US_ASCII).endsWith("Content-Type: image/jpeg\r\n\r\n"));
        out.reset();out.write(prefix);out.write(jpeg);out.write(suffix);
        check(Arrays.equals(jpeg,Arrays.copyOfRange(out.toByteArray(),prefix.length,prefix.length+jpeg.length)));
        check(new String(suffix,StandardCharsets.US_ASCII).equals("\r\n--slowbooks-test--\r\n"));
        reject(()->Protocol.multipartPrefix(boundary,"bad\r\nname.jpg","image/jpeg"));
        reject(()->Protocol.multipartPrefix("bad\r\n",filename,"image/jpeg"));
        File f=File.createTempFile("slowbooks-test",".bin");
        try{
            Files.write(f.toPath(),"abc".getBytes(StandardCharsets.US_ASCII));
            check(Protocol.sha256(f).equals("ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"));
        }finally{Files.deleteIfExists(f.toPath());}
        System.out.println("PASS: "+passed+" protocol assertions");
    }
}
