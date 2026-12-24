package com.slowbooks.companion;

import android.app.Activity;
import android.app.AlertDialog;
import android.content.ClipData;
import android.content.Intent;
import android.graphics.Bitmap;
import android.graphics.BitmapFactory;
import android.graphics.Color;
import android.net.Uri;
import android.os.Bundle;
import android.provider.MediaStore;
import android.text.InputType;
import android.view.Gravity;
import android.view.View;
import android.view.WindowManager;
import android.widget.*;
import androidx.core.content.FileProvider;
import java.io.*;
import java.util.Date;
import java.util.concurrent.*;
import java.util.function.Consumer;

/** One connection and one temporary capture at a time; never posts accounting entries. */
public final class MainActivity extends Activity {
    private static final int CAMERA=11, PICK=12;
    private static final int INK=Color.rgb(24,43,41), MUTED=Color.rgb(76,98,94);
    private final ExecutorService worker=Executors.newSingleThreadExecutor();
    private CredentialStore vault;
    private Connection connection;
    private SlowBooksApi.Record record;
    private Photo photo;
    private File cameraFile;
    private Uri cameraUri;
    private boolean busy, destroyed, uploadAttempted;
    private LinearLayout body;
    private TextView status, recordText, photoText;
    private ImageView preview;
    private Spinner types;
    private EditText idField;
    private Button lookup, camera, pick, upload, discard, disconnect;
    private final java.util.List<View> controls=new java.util.ArrayList<>();

    private static final class Photo {
        final File file; final String mime, filename, hash; final Bitmap bitmap;
        final long size;
        Photo(File f,String mime,String filename,String hash,Bitmap bitmap) {
            this.file=f; this.mime=mime; this.filename=filename; this.hash=hash; this.bitmap=bitmap; size=f.length();
        }
    }
    @Override public void onCreate(Bundle saved) {
        super.onCreate(saved);
        getWindow().addFlags(WindowManager.LayoutParams.FLAG_SECURE);
        vault=new CredentialStore(this);
        if (saved!=null) {
            // A killed activity may have left a camera URI outstanding.
            // Do not restore image or token inputs from a saved instance.
            Uri old=saved.getParcelable("camera_uri");
            if (old!=null) revokeUriPermission(old,Intent.FLAG_GRANT_READ_URI_PERMISSION|Intent.FLAG_GRANT_WRITE_URI_PERMISSION);
        }
        purgeCaptureFiles();
        try {
            connection=vault.load();
            if (connection==null) showConnect("Create a separate device token on your SlowBooks server.");
            else {
                showWorkspace();
                message("Checking the saved connection…");
                run(() -> { SlowBooksApi.verify(connection); return true; },
                        ignored -> message("Connected. Choose a record to attach a photograph."),
                        e -> { forgetAfterFailure(e); });
            }
        } catch (Exception e) {
            try { vault.clear(); } catch (Exception ignored) {}
            connection=null;
            showConnect("Stored credentials were unavailable. Revoke the old token on your server and reconnect.");
        }
    }
    @Override protected void onSaveInstanceState(Bundle out) {
        super.onSaveInstanceState(out);
        if(cameraUri!=null) out.putParcelable("camera_uri",cameraUri);
    }
    @Override protected void onDestroy() {
        destroyed=true;
        revokeCamera();
        worker.shutdownNow();
        clearPhoto();
        if(cameraFile!=null) cameraFile.delete();
        super.onDestroy();
    }
    private int dp(int value) { return (int)(value*getResources().getDisplayMetrics().density+0.5f); }
    private void screen(String heading,String subtitle) {
        controls.clear();
        ScrollView scroll=new ScrollView(this);
        scroll.setFillViewport(true);
        scroll.setBackgroundColor(Color.rgb(245,249,247));
        body=new LinearLayout(this);
        body.setOrientation(LinearLayout.VERTICAL);
        body.setPadding(dp(22),dp(22),dp(22),dp(28));
        scroll.addView(body);
        scroll.setOnApplyWindowInsetsListener((v,insets)->{
            v.setPadding(insets.getSystemWindowInsetLeft(),insets.getSystemWindowInsetTop(),
                    insets.getSystemWindowInsetRight(),insets.getSystemWindowInsetBottom());
            return insets;
        });
        setContentView(scroll);
        TextView title=text(heading,27,INK);
        title.setTypeface(null,android.graphics.Typeface.BOLD);
        text(subtitle,15,MUTED);
        status=text("",15,INK);
        status.setAccessibilityLiveRegion(View.ACCESSIBILITY_LIVE_REGION_POLITE);
    }
    private TextView text(String value,int size,int color) {
        TextView t=new TextView(this);
        t.setText(value); t.setTextSize(size); t.setTextColor(color);
        t.setTextIsSelectable(false);
        LinearLayout.LayoutParams p=new LinearLayout.LayoutParams(-1,-2);
        p.bottomMargin=dp(10); body.addView(t,p);
        return t;
    }
    private void section(String title) {
        TextView t=text(title,18,INK);
        t.setTypeface(null,android.graphics.Typeface.BOLD);
    }
    private EditText field(String label,String hint,int inputType) {
        TextView caption=text(label,14,INK);
        EditText e=new EditText(this);
        e.setId(View.generateViewId()); caption.setLabelFor(e.getId());
        e.setHint(hint); e.setSingleLine(true); e.setInputType(inputType);
        e.setSaveEnabled(false); e.setFreezesText(false);
        e.setImportantForAutofill(View.IMPORTANT_FOR_AUTOFILL_NO);
        e.setTextColor(INK);
        body.addView(e,new LinearLayout.LayoutParams(-1,-2));
        controls.add(e);
        return e;
    }
    private Button button(String title,Runnable action) {
        Button b=new Button(this);
        b.setText(title); b.setAllCaps(false);
        b.setOnClickListener(v->action.run());
        LinearLayout.LayoutParams p=new LinearLayout.LayoutParams(-1,-2);
        p.topMargin=dp(6); body.addView(b,p);
        controls.add(b); return b;
    }
    private void message(String text) { if (status!=null) status.setText(text); }
    private void refresh() {
        for(View c:controls) c.setEnabled(!busy);
        if(connection!=null && upload!=null) {
            upload.setEnabled(!busy && record!=null && photo!=null && !uploadAttempted);
            discard.setEnabled(!busy && photo!=null);
        }
    }
    private void showConnect(String note) {
        record=null; photo=null; upload=null;
        screen("SlowBooks Companion","Securely connect to your own SlowBooks server.");
        message(note);
        EditText address=field("Server address","https://books.example.com",InputType.TYPE_CLASS_TEXT|InputType.TYPE_TEXT_VARIATION_URI);
        EditText company=field("Company database (optional)","example.db",InputType.TYPE_CLASS_TEXT|InputType.TYPE_TEXT_FLAG_NO_SUGGESTIONS);
        EditText secret=field("Device API token","sbp_…",InputType.TYPE_CLASS_TEXT|InputType.TYPE_TEXT_VARIATION_PASSWORD);
        text("On the computer, create a bookkeeper token for this phone in Settings › Users and security › API Tokens. Leave backup, payroll and import grants off.",14,MUTED);
        button("Verify connection",()->{
            final String origin, selector, token;
            try {
                origin=Protocol.origin(address.getText().toString());
                selector=Protocol.company(company.getText().toString());
                token=Protocol.token(secret.getText().toString());
            } catch(IllegalArgumentException e) {message(e.getMessage());return;}
            secret.setText("");
            run(()->{
                Connection candidate=SlowBooksApi.connect(origin,selector,token);
                SlowBooksApi.verify(candidate); // Verify explicit company routing before saving.
                return candidate;
            },candidate->new AlertDialog.Builder(this)
                .setTitle("Trust this connection?")
                .setMessage(candidate.origin+"\n"+candidate.companyDisplay()+"\nToken: "+candidate.label+
                    "\nRole: bookkeeper\n\nOnly continue if this is your intended server and company.")
                .setNegativeButton("Cancel",null)
                .setPositiveButton("Connect",(d,w)->run(()->{vault.save(candidate);return candidate;},
                    saved->{connection=saved;showWorkspace();message("Connected. Select an existing record.");},
                    e->{message("Unable to save encrypted credentials. Revoke the token if not using it.");}))
                .show(),e->message(error(e)));
        });
        text("HTTPS with a trusted certificate is required. The app does not accept HTTP or bypass certificate checks. A token is not your SlowBooks password.",14,MUTED);
    }
    private void showWorkspace() {
        screen(connection.companyDisplay(),"Connected to "+connection.origin);
        text("Device: "+connection.label+" • bookkeeper\nLocal connection expires "+java.text.DateFormat.getDateInstance().format(
            new Date(connection.issuedAt+Protocol.LOCAL_LIFETIME_MS)),13,MUTED);
        section("1. Find the accounting record");
        types=new Spinner(this);
        ArrayAdapter<Protocol.RecordType> adapter=new ArrayAdapter<>(this,android.R.layout.simple_spinner_item,Protocol.RecordType.values());
        adapter.setDropDownViewResource(android.R.layout.simple_spinner_dropdown_item);
        types.setAdapter(adapter); body.addView(types); controls.add(types);
        idField=field("Record ID (internal numeric ID)","Example: 125",InputType.TYPE_CLASS_NUMBER);
        lookup=button("Look up record",()->{
            final long id;
            try {id=Protocol.checkedId(Long.parseLong(idField.getText().toString()));}
            catch (Exception e) {message("Enter the positive internal record ID shown by SlowBooks.");return;}
            final Protocol.RecordType type=(Protocol.RecordType)types.getSelectedItem();
            record=null;recordText.setText("No record verified.");refresh();
            run(()->SlowBooksApi.lookup(connection,type,id),found->{
                record=found;recordText.setText(found.summary);message("Check the record details before capturing evidence.");
            },e->forgetAfterFailure(e));
        });
        recordText=text("No record verified.",15,INK);
        types.setOnItemSelectedListener(new android.widget.AdapterView.OnItemSelectedListener(){
            public void onItemSelected(android.widget.AdapterView<?> p,View v,int pos,long id){invalidateRecord();}
            public void onNothingSelected(android.widget.AdapterView<?> p){invalidateRecord();}
        });
        idField.addTextChangedListener(new android.text.TextWatcher(){
            public void beforeTextChanged(CharSequence s,int start,int count,int after){}
            public void onTextChanged(CharSequence s,int start,int before,int count){invalidateRecord();}
            public void afterTextChanged(android.text.Editable e){}
        });
        section("2. Capture the check or invoice");
        photoText=text("No photo selected.",14,MUTED);
        preview=new ImageView(this);preview.setAdjustViewBounds(true);preview.setMaxHeight(dp(260));
        preview.setScaleType(ImageView.ScaleType.FIT_CENTER);
        preview.setContentDescription("Document photo preview");
        body.addView(preview,new LinearLayout.LayoutParams(-1,-2));
        camera=button("Take full-resolution photo",this::launchCamera);
        pick=button("Choose existing photo",this::launchPicker);
        discard=button("Discard photo",()->{clearPhoto();message("Photo discarded.");refresh();});
        section("3. Confirm and attach");
        upload=button("Review upload",this::confirmUpload);
        text("Your original image bytes are uploaded only after confirmation. No payments, journal entries or new transactions are created.",14,MUTED);
        disconnect=button("Forget connection",()->new AlertDialog.Builder(this)
            .setTitle("Forget this phone's connection?")
            .setMessage("This deletes the local credential and photo. It does not revoke the token on the server; revoke it in Settings, API Tokens.")
            .setNegativeButton("Cancel",null).setPositiveButton("Forget",(d,w)->forget()).show());
        refresh();
    }
    private void invalidateRecord(){
        record=null;
        if(recordText!=null)recordText.setText("No record verified.");
        refresh();
    }
    private File captureDir() {
        File dir=new File(getCacheDir(),"capture");
        if(!dir.isDirectory()&&!dir.mkdirs())throw new IllegalStateException("Unable to create temporary capture folder.");
        return dir;
    }
    private void purgeCaptureFiles() {
        File[] files=new File(getCacheDir(),"capture").listFiles();
        if(files!=null)for(File file:files)if(file.isFile())file.delete();
    }
    private void launchCamera(){
        if(busy)return;
        clearPhoto();
        try {
            cameraFile=File.createTempFile("capture-",".jpg",captureDir());
            cameraUri=FileProvider.getUriForFile(this,getPackageName()+".capture",cameraFile);
            Intent i=new Intent(MediaStore.ACTION_IMAGE_CAPTURE);
            i.putExtra(MediaStore.EXTRA_OUTPUT,cameraUri);
            i.setClipData(ClipData.newRawUri("capture",cameraUri));
            i.addFlags(Intent.FLAG_GRANT_WRITE_URI_PERMISSION|Intent.FLAG_GRANT_READ_URI_PERMISSION);
            startActivityForResult(i,CAMERA);
        } catch(Exception e) {
            revokeCamera(); if(cameraFile!=null)cameraFile.delete();cameraFile=null;
            message("Camera not available. Choose an existing photograph instead.");
        }
        refresh();
    }
    private void revokeCamera(){
        if(cameraUri!=null) {
            revokeUriPermission(cameraUri,Intent.FLAG_GRANT_READ_URI_PERMISSION|Intent.FLAG_GRANT_WRITE_URI_PERMISSION);
            cameraUri=null;
        }
    }
    private void launchPicker(){
        if(busy)return;
        clearPhoto();
        Intent i=new Intent(Intent.ACTION_OPEN_DOCUMENT).addCategory(Intent.CATEGORY_OPENABLE).setType("image/*");
        try {startActivityForResult(i,PICK);} catch(Exception e){message("No compatible photo picker is available.");}
        refresh();
    }
    @Override protected void onActivityResult(int request,int result,Intent data) {
        super.onActivityResult(request,result,data);
        if(request==CAMERA) {
            revokeCamera(); File f=cameraFile;cameraFile=null;
            if(result!=RESULT_OK||f==null||connection==null) {if(f!=null)f.delete();return;}
            run(()->inspect(f),this::setPhoto,e-> {f.delete();message("Invalid or oversized image. Take another photo.");});
        } else if(request==PICK && result==RESULT_OK && data!=null && data.getData()!=null && connection!=null) {
            Uri source=data.getData();
            run(()->{
                File f=File.createTempFile("capture-",".img",captureDir());
                try {
                    try(InputStream in=getContentResolver().openInputStream(source);OutputStream out=new FileOutputStream(f)){
                        if(in==null)throw new IOException("No image data.");
                        Protocol.copy(in,out,Protocol.MAX_BYTES);
                    }
                    return inspect(f);
                } catch(Exception e){f.delete();throw e;}
            },this::setPhoto,e->message("Choose a valid JPEG, PNG or WebP image under 50 MB."));
        }
    }
    private Photo inspect(File f)throws Exception{
        if(f.length()<=0||f.length()>Protocol.MAX_BYTES)throw new IOException("Invalid size.");
        byte[] header=new byte[12];
        try(DataInputStream in=new DataInputStream(new FileInputStream(f))){in.readFully(header);}
        String mime=Protocol.sniff(header);
        BitmapFactory.Options bounds=new BitmapFactory.Options();bounds.inJustDecodeBounds=true;
        BitmapFactory.decodeFile(f.getAbsolutePath(),bounds);
        if(bounds.outWidth<=0||bounds.outHeight<=0||bounds.outWidth>20000||bounds.outHeight>20000||
                (long)bounds.outWidth*bounds.outHeight>100_000_000L)throw new IOException("Invalid image dimensions.");
        BitmapFactory.Options opts=new BitmapFactory.Options();opts.inSampleSize=1;
        while(Math.max(bounds.outWidth,bounds.outHeight)/opts.inSampleSize>1200)opts.inSampleSize*=2;
        Bitmap bitmap=BitmapFactory.decodeFile(f.getAbsolutePath(),opts);
        if(bitmap==null)throw new IOException("Invalid image.");
        return new Photo(f,mime,Protocol.filename(mime),Protocol.sha256(f),bitmap);
    }
    private void setPhoto(Photo p){
        clearPhoto();photo=p;preview.setImageBitmap(p.bitmap);
        photoText.setText(p.filename+"\n"+p.size+" bytes • SHA-256\n"+p.hash);
        message("Image ready. Verify the record and review before upload.");
    }
    private void clearPhoto(){
        if(preview!=null)preview.setImageDrawable(null);
        if(photo!=null){photo.file.delete();photo.bitmap.recycle();photo=null;}
        uploadAttempted=false;
        if(photoText!=null)photoText.setText("No photo selected.");
    }
    private void confirmUpload(){
        if(busy||record==null||photo==null||uploadAttempted)return;
        SlowBooksApi.Record approved=record;
        Photo selected=photo;
        new AlertDialog.Builder(this).setTitle("Attach this original image?")
            .setMessage(connection.companyDisplay()+"\n\n"+approved.summary+"\n\n"+selected.filename+
                "\n"+selected.size+" bytes. This will not create or pay a transaction.")
            .setNegativeButton("Cancel",null).setPositiveButton("Upload",(d,w)->{
                uploadAttempted=true;
                Connection saved=connection;
                message("Uploading and checking stored bytes…");
                run(()->{
                    long id=SlowBooksApi.upload(saved,approved,selected.file,selected.filename,selected.mime,selected.hash);
                    // A successful POST must never be repeated just because its read-back failed.
                    try {
                        boolean same=SlowBooksApi.verifyBytes(saved,id,selected.size,selected.hash);
                        return "Attachment #"+id+(same?" saved; original bytes verified.":" saved, but byte verification did not match. Inspect it on the server.");
                    }catch(Exception e){return "Attachment #"+id+" saved; byte verification unavailable. Inspect it on the server.";}
                },summary->{clearPhoto();message(summary);},e->{
                    // A lost response can mean a committed upload. Do not blindly retry.
                    message("Upload not confirmed. "+error(e)+" Check the record's attachments on your computer for "+selected.filename+
                        " before capturing or sending again. Resend is disabled.");
                });
            }).show();
    }
    private void forgetAfterFailure(Exception e){
        if(e instanceof SlowBooksApi.Refusal && ((SlowBooksApi.Refusal)e).status==401
                || e instanceof SlowBooksApi.UnsafeIdentity){
            forget();
            message("The connection was refused or changed. Revoke the old token and reconnect.");
        }else message(error(e));
    }
    private void forget(){
        clearPhoto();record=null;connection=null;
        try{vault.clear();showConnect("Local credential removed. Revoke its token in SlowBooks Settings.");}
        catch(Exception e){showConnect("Could not confirm local erasure. Revoke the old token on the server and clear app data.");}
    }
    private String error(Exception e){
        if(e instanceof SlowBooksApi.Refusal || e instanceof SlowBooksApi.UnsafeIdentity)return e.getMessage();
        if(e instanceof javax.net.ssl.SSLException)return "The HTTPS certificate or server name could not be verified.";
        if(e instanceof java.net.SocketTimeoutException)return "The server did not respond in time.";
        return "Could not complete the request. Check the server, company, token and network.";
    }
    private <T> void run(Callable<T> work,Consumer<T> success,Consumer<Exception> failure){
        if(busy||destroyed)return;
        busy=true;refresh();
        worker.execute(()->{
            try{
                T result=work.call();
                runOnUiThread(()->{if(destroyed){if(result instanceof Photo){Photo p=(Photo)result;p.file.delete();p.bitmap.recycle();}return;}busy=false;success.accept(result);refresh();});
            }catch(Exception e){runOnUiThread(()->{if(!destroyed){busy=false;failure.accept(e);refresh();}});}
        });
    }
}
