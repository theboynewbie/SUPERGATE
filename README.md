# Supergate 3.5.2

Gateway AI self-hosted untuk OpenCode dengan dashboard Bahasa Indonesia, kuota gabungan, failover dan streaming.

## Gemini Web dalam satu stack

Menu **Gemini Web** memakai [gemini-web2api-go v4.33.0](https://github.com/zexadev/gemini-web2api-go/tree/v4.33.0), mesin gateway yang dipakai Gemination. Layanan ini terpisah dari Google AI Studio. Fitur MCP, terminal, dan Studio desktop tidak ikut dipasang. Aplikasi tetap memakai satu kunci klien Supergate. Akun dan percakapan dari instalasi lain tidak disalin otomatis.

### Aktifkan

Gunakan Docker Compose v2.17+ pada Docker Standalone. Cadangkan volume saat stack berhenti. Pertahankan nama proyek, MASTER_KEY, ADMIN_USERNAME, ADMIN_PASSWORD, DB_FILE dan pengaturan jaringan instalasi lama. Jangan gunakan ulang kunci admin lama sebagai kunci internal.

Di Portainer berbasis Git, pilih `refs/heads/main` dan satu Compose path `docker-compose.yml`. Kosongkan Additional Compose paths. Klik **Pull and redeploy** pada stack yang sama. Berkas tambahan lama tetap tersedia untuk kompatibilitas. Build memerlukan akses ke Docker Hub, GitHub, Go modules dan PyPI. Berkas `portainer.yml` untuk image lokal hanya menjalankan Supergate dasar.

Biarkan **SG_WEB_KEY** dan **SG_WEB_ADMIN** kosong untuk membuat dua kunci internal acak saat pertama kali dijalankan. Keduanya disimpan di volume privat `sg_web_keys`. Gateway hanya bisa membacanya. Jika sudah mengisi kedua variabel di Portainer, pertahankan nilainya. Gunakan dua nilai berbeda, masing-masing minimal 32 karakter alfanumerik. Konfigurasi sebagian atau tidak valid menghentikan startup. MASTER_KEY tetap dipakai untuk data Supergate. Jangan ganti saat upgrade.

Untuk instalasi dari CLI jalankan

```bash
docker compose config -q
docker compose up -d --build
docker compose ps
```

Kedua container memakai namespace jaringan bersama. Hanya Supergate menerbitkan port 4010. Port 8083 hanya mendengarkan di loopback namespace itu. Gunakan HTTPS dan batasi akses portal admin. Jangan arahkan tunnel publik ke 8083. Pastikan supergate dan gemini-web berjalan. Buka menu Gemini Web dan periksa daftar akun.

### Gunakan dan uji

1. Di **Gemini Web → Tambah akun**, beri label dan masukkan sesi Gemini milik sendiri di portal privat. Sesi memberi akses ke akun. Gateway menyimpan cookie dalam SQLite di volume `gemini_web_data` tanpa enkripsi aplikasi. Lindungi host, volume dan backup. Gunakan akun khusus dan ikuti ketentuan Google. Hindari memakai sesi yang sama di dua gateway.
2. Klik **Cek sesi**. Status kesehatan didasarkan pada permintaan terakhir. Respons chat bisa berasal dari mode anonim. Gunakan pemeriksaan sesi untuk memastikan login. Gateway memperbarui sesi yang didukung secara otomatis. Waktu kedaluwarsa pasti tidak tersedia.
3. Klik **Pilih model**, periksa paket, tarif dan akses, lalu **Tes & gunakan**. Chat saja dipilih untuk rute baru. Hapus centang bila ingin menguji tool calling. Rute baru disimpan setelah tes berhasil. Permintaan berikutnya melalui auto atau pool bisa diteruskan ke Gemini Web. Perhatikan bahwa prompt dapat dikirim ke akun berbeda sesuai rotasi. Percakapan sementara diminta bila tersedia. Gunakan hanya dengan klien yang saling tepercaya.
4. Uji di **Playground** dengan ID model, lalu periksa **Aktivitas** dan perbarui **Gemini Web**. Jika nama model dipakai oleh provider lain, periksa provider yang benar-benar melayani. Statistik per akun menghitung hingga 500 permintaan gateway terakhir, termasuk tes yang dicatat gateway. Jumlah token adalah estimasi. Angka tersebut tidak mengukur sisa kuota Google.
5. Strict Model aktif pada volume baru. Pengaturan runtime tersimpan mengalahkan default saat restart. Gateway menangani rotasi akun dan penurunan model. Supergate menangani failover antar-rute sebelum hasil pertama. Batas manual Supergate berlaku bersama untuk semua akun Gemini Web. Dashboard tidak menampilkan isi sesi atau kunci internal.

Untuk berhenti memakai Gemini Web, jeda seluruh rutenya dari menu Provider. Pertahankan volume data, gemini_web_data, dan sg_web_keys saat memperbarui stack. Tes offline tersedia melalui `python test_web_bootstrap.py` dan `python test_gemini_web.py`.

## Impor kunci beberapa provider

Buka **Provider → Tambah cepat**, lalu tempel satu kunci per baris. Pratinjau di browser hanya menampilkan nomor baris dan provider. Pilihan manual berlaku untuk seluruh batch. Gunakan **Deteksi otomatis** untuk batch campuran. Jika awalan tidak unik, pilih provider atau gunakan format `NAMA_VARIABEL=nilai` berikut. Tempel hanya baris kunci provider yang dimaksud.

| Provider | Format otomatis atau label |
| --- | --- |
| Adaption Labs | `pt_live_` atau `ADAPTION_API_KEY` |
| AI Horde | `0000000000` untuk anonim, `AI_HORDE_API_KEY` untuk kunci pribadi |
| BazaarLink | `sk-bl-` atau `BAZAARLINK_API_KEY` |
| Cloudflare AI | `AccountID:token`, `cfut_`, `cfat_` atau `CLOUDFLARE_API_TOKEN` |
| CoArena | `coa_` atau `COARENA_API_KEY` |
| Google AI (Gemini) | `AIza`, `AQ.`, `GOOGLE_API_KEY` atau `GEMINI_API_KEY` |
| Kado | `kado_live_`, `kado_eu_` atau `KADO_API_KEY` |
| Kilo | `kilo_pat_`, `kilo_bot_` atau `KILO_API_KEY` |
| OpenRouter | `sk-or-` atau `OPENROUTER_API_KEY` |
| TokenRouter | `TOKENROUTER_API_KEY` |
| Groq | `gsk_` atau `GROQ_API_KEY` |

### Adaption Labs

Buka **Provider → Tambah cepat → Adaption Labs**. Masukkan API key dan [ID stack](https://docs.adaptionlabs.ai/inference-stacks/generate-a-model-response/) milik organisasi, misalnya `stack/deepseek-v4-1-flash-1017-1`. Ubah ID bila berbeda. Seluruh key dalam satu impor harus memiliki akses ke stack tersebut. Pilih tarif sesuai [paket dan biaya akun](https://docs.adaptionlabs.ai/inference-stacks/models/). Label gratis adalah konfirmasi admin. Jangan memilihnya hanya karena akun memiliki kredit percobaan. Tes chat tetap dapat dikenai biaya. Untuk key satu organisasi dengan kuota bersama, beri label akun yang sama di Kuota pool.

Tambah cepat menguji stack langsung di `POST /api/v1/responses`. **Pilih model** memakai `GET /api/v1/stacks` dan dapat menguji fungsi ping untuk mengaktifkan coding. Gunakan stack khusus tanpa data sensitif atau memori bersama. Adapter mengirim store=false dan hanya meneruskan definisi fungsi klien. Tanpa fungsi, tools dikirim sebagai daftar kosong agar konektor bawaan stack tidak otomatis aktif.

Klien tetap memakai /v1/chat/completions. Dukungan meliputi teks, riwayat, panggilan fungsi dan hasilnya. Streaming untuk stack ini dibuffer sampai jawaban lengkap tersedia lalu dikirim sebagai SSE. Input gambar, stop dan beberapa pilihan jawaban sekaligus belum didukung. Jalankan `python test_adaption.py` untuk simulasi tanpa kredensial.

### Rotasi dan failover semua provider

Di **Kuota pool → Strategi**, pilih **Bergiliran** untuk membagi permintaan di antara kunci aktif yang cocok dalam provider dan tingkat tarif yang sama. Strategi bawaan juga merotasi kunci, dengan mempertimbangkan kuota terukur dan mempertahankan pilihan sesi bila header X-Supergate-Session dikirim. Pilih **Prioritas utama lalu cadangan** untuk mendahulukan kunci utama. Pengaturan juga berlaku pada auto dan ID model langsung. Model coding memerlukan rute yang mendukung tool calling.

Untuk CoArena dan provider lain tanpa pengelompokan khusus, setiap rute memiliki jeda sendiri. Jika beberapa kunci berbagi satu akun, isi **Kuota pool → Atur → Label akun** dengan nilai yang sama agar 429 dan 402 menjeda kelompok tersebut. Gemini tetap memakai nomor proyek. Groq dan OpenRouter tetap memakai kelompok kuota bersama secara bawaan. Beri label berbeda hanya untuk akun independen. Batas manual lokal tetap berlaku bersama sesuai pengaturan provider.

Sebelum streaming dimulai, timeout, 408 atau 5xx menjeda rute yang gagal. Respons 401/403 memblokir kunci yang ditolak. Gateway mencoba rute berikutnya yang tersedia untuk permintaan yang sama. Mulai 3.4.2, HTTP 200 dengan JSON error, respons rusak, dan streaming yang putus sebelum jawaban atau tool call pertama juga mencoba rute cadangan. Metadata role dan heartbeat ditahan sampai ada hasil yang dapat diteruskan. Setelah jawaban mulai dialirkan, permintaan tidak diulang; jika terputus, klien menerima SSE error dan percobaan dicatat gagal. Jalankan `python test_rotation.py` dan `python test_failover_payloads.py` untuk simulasi tanpa key asli.

### CoArena

Buka [pengaturan API CoArena](https://coarena.ai/account/api) dan gunakan kunci pribadi dengan izin `inference:write`. Baca syarat Model API dan tinjau penggunaan data sebelum memutuskan untuk mengaktifkannya. CoArena menyimpan permintaan dan balasan serta dapat melisensikan data tersebut. Hindari mengirim data sensitif. Lihat [referensi CoArena](https://coarena.ai/developers).

Di **Tambah cepat**, tempel kunci lengkap. Supergate mengenali awalan `coa_` dan menerima salinan header `Authorization: Bearer coa_…`. Katalog model bersifat publik. Tes chat menentukan apakah kunci bisa digunakan. Jika muncul `insufficient_scope`, periksa izin kunci. Jika muncul `model_api_terms_required`, periksa persetujuan syarat Model API pada akun. Untuk `invalid_api_key`, periksa apakah kunci utuh dan aktif.

Untuk Cloudflare Workers AI, sertakan Account ID 32 karakter heksadesimal jika token tidak bisa membaca daftar akun atau ada lebih dari satu akun. Gunakan token dengan izin Workers AI yang sesuai. Kilo menggunakan token langsung tanpa login OAuth dan tanpa refresh otomatis.

Impor cepat tujuh provider tambahan menguji chat teks saja. Buka **Pilih model** dan tes dengan tool untuk mengaktifkan coding. Supergate melewati model yang mencantumkan tarif teks atau permintaan berbayar. BazaarLink, Kilo dan TokenRouter perlu mencantumkan harga input dan output nol di katalog untuk pemilihan otomatis. Jika tidak ada kandidat, periksa paket dan tarif sebelum menambahkan model manual. Tes dapat memakai kuota atau dikenai biaya. Batas lokal di Supergate terpisah dari saldo provider.

## Tes model melalui reverse proxy

Sejak versi 3.3.1, Supergate menggunakan POST /admin/model-tests untuk memulai tes dan GET /admin/model-tests/{id} untuk memeriksa hasil tanpa mengulang chat. Proses tes tetap berjalan jika dialog ditutup. Gunakan satu worker dan satu replika karena sesi dan hasil tes berada di memori. Hasil tersedia lima menit setelah tes selesai. Jangan cache /admin atau /admin/* di proxy. Pertahankan cookie dan header X-Supergate-Portal.

Jika dashboard melaporkan HTML, periksa path, status HTTP, waktu dan Ray ID (jika ada) di log proxy dan Portainer. Periksa model aktif sebelum mencoba ulang. Jangan bagikan cookie, HAR, API key atau token. Untuk upgrade dari 3.3.x melalui Git, pertahankan variabel dan volume, lalu pilih **Pull and redeploy** di Portainer. Muat ulang halaman tanpa cache.

## Tes chat Gemini Helium

Di **Provider → Pilih model**, pilih `gemini-helium`, centang **Chat saja**, periksa tarif akun dan klik **Tes & gunakan**. Pilihan akan menampilkan **Gemini native**. Tes ini mengirim satu permintaan generasi. Memeriksa status tes tidak mengirim ulang pesan. Bila tes berhasil, pilih ID model yang sama di **Playground** untuk mencoba rute tersebut. Tes chat saja menonaktifkan rute itu untuk alias `coding`. Untuk menguji tool, ulangi tes tanpa centang **Chat saja**.

Sejak Supergate 3.4.1, gateway memakai API Google `streamGenerateContent` untuk tes chat saja dan permintaan teks sederhana non-streaming ke `gemini-helium` dan `gemini-4-helium`. Supergate menggabungkan potongan jawaban menjadi satu respons Chat Completions. Untuk `gemini-helium`, jalur ini memakai tingkat penalaran `minimal` agar respons lebih cepat. Permintaan streaming dari klien, tool, pesan sistem, multimodal dan opsi tambahan tetap memakai endpoint kompatibel OpenAI. Keberhasilan tes teks hanya memastikan akses ke jalur teks tersebut.

Saat tes berjalan, perhatikan tahap dan durasi di dialog. Katalog memiliki batas waktu 12 detik per operasi jaringan. Untuk tes chat, batas koneksi 10 detik dan batas tunggu data 90 detik per pembacaan. Jika koneksi gagal, periksa DNS dan akses HTTPS keluar dari container ke `generativelanguage.googleapis.com`. Jika belum ada header respons atau aliran jawaban terhenti, catat pesan dan waktunya. Timeout saja tidak membuktikan kuota habis. Tes yang gagal tidak mengganti model. Permintaan yang sudah terkirim tetap bisa memakai kuota.

## Pilih model dari katalog provider

Buka **Provider → Pilih model** pada kartu key. Katalog dibaca saat dialog dibuka, saat Perbarui katalog ditekan, dan sebelum menyimpan. Kunci tetap berada di server. Cari dengan nama tampilan atau ID. Model yang dinyatakan tidak mendukung chat dinonaktifkan di daftar. Periksa tarif akun, pilih model, lalu klik **Tes & gunakan**. Tes memakai kuota. Jika model hanya menerima chat, centang Chat saja. Hanya tes yang menghasilkan panggilan ping yang mengaktifkan model untuk coding.

Satu rute memakai satu model aktif. Tes yang berhasil mengganti model pada rute itu, mengaktifkan rute dan mengatur tarif sesuai pilihan. Jika tes gagal, model lama tetap tersimpan. Refresh katalog dan upgrade tidak mengganti model. Endpoint /v1/models hanya memublikasikan model aktif yang diizinkan dan alias gateway. Katalog bukan jaminan akses atau tarif gratis. Server tidak memeriksa status tagihan akun secara otomatis.

## Portal admin

Di Portainer → Stacks → supergate → Edit stack settings → Environment variables, isi `ADMIN_USERNAME` dan `ADMIN_PASSWORD` (minimal 12 karakter, berbeda dari MASTER_KEY). Gunakan password unik dari pengelola kata sandi. Simpan nilai ini hanya di Portainer. Administrator Docker atau Portainer dapat melihat variabel container.

Saat upgrade dari versi token, pertahankan MASTER_KEY dan volume yang sama. Bila ADMIN_PASSWORD kosong, ADMIN_TOKEN lama menjadi password sementara. Setelah mengisi ADMIN_PASSWORD, hapus ADMIN_TOKEN dari pengaturan dan redeploy. Username default mengikuti docker-compose.yml. Login langsung dengan Bearer token admin tidak berlaku lagi. Kunci sg_ untuk API dan OpenCode tetap berfungsi.

Akses portal melalui HTTPS atau localhost via SSH tunnel. Cookie sesi HttpOnly berlaku 8 jam. Logout dan restart container membatalkan sesi. Sepuluh percobaan gagal dalam satu menit menunda login hingga batas percobaan kembali tersedia. Untuk reset password, ubah ADMIN_PASSWORD di Portainer dan redeploy.

## Failover Gemini per proyek

Di Provider, pilih tombol Proyek di setiap key Gemini. Masukkan **Project number** berupa angka dari Google Cloud Console, bukan API key, nama, atau Project ID. Gunakan nomor yang benar dan sama untuk seluruh key satu proyek. Nomor ini ditentukan admin dan tidak diverifikasi otomatis. Untuk impor massal, tempel key satu proyek per batch. Gunakan hanya proyek dengan alokasi independen yang diizinkan oleh Google.

Jika HTTP 429 diterima sebelum streaming, permintaan yang sama langsung mencoba rute lain yang cocok tanpa menunggu Retry-After. Misalnya bila key 1 dan 2 satu proyek, key 3 proyek independen, urutannya adalah 1 lalu 3. Respons yang sudah mulai dikirim tidak diulang. Tidak ada jaminan latensi nol. Bila key pemicu belum memiliki nomor proyek, semua key Gemini dijeda. Nomor lama kosong secara default. Saat semua pilihan terkena limit, klien menerima HTTP 429. Jeda tersimpan di SQLite.

Dalam mode **Manual** di **Kuota pool → Atur**, batas harian dan RPM Gemini berlaku per proyek dengan nilai yang sama. Dua proyek independen dengan batas 100 memberi 200 percobaan lokal. Dua key dalam satu proyek tetap 100. Tanpa nomor proyek, semua key berbagi satu batas. Key tanpa nomor tidak menambah kapasitas dan mengikuti batas konservatif seluruh Gemini. Pemakaian lama tanpa nomor tetap mengurangi total sampai reset. Angka ini perkiraan lokal, bukan saldo Google. Kuota aplikasi tetap dihitung sekali per permintaan klien.

Pilih **Bergiliran** untuk merotasi key Gemini yang cocok, atau **Prioritas utama lalu cadangan** untuk failover saja. Strategi bawaan merotasi key tanpa sesi dan mempertahankan pilihan untuk sesi yang sama bila memungkinkan. Gunakan model **pool** atau **auto** untuk dua key dengan model chat berbeda. ID model spesifik hanya memakai rute dengan ID tersebut. HTTP 408, 5xx dan gangguan koneksi sebelum streaming menjeda rute Gemini yang bermasalah.

## Tambah cepat Gemini, Groq dan OpenRouter

Untuk upgrade dari v2.1, v3.0, v3.1 atau v3.2, cadangkan volume data saat stack berhenti, pertahankan MASTER_KEY, nama stack dan DB_FILE. Gunakan Pull and redeploy di Portainer. Periksa label versi 3.5.2 di dashboard. Bila masih versi lama, pastikan image dibangun ulang dari commit terbaru. Tabel statistik ditambahkan otomatis dan dimulai dari nol.

1. Gunakan proyek Gemini Developer API yang sudah dipastikan berada di Free Tier melalui [AI Studio](https://aistudio.google.com/api-keys). Jangan kirim key ke chat atau masukkan ke Git.
2. Buka Provider → Tambah cepat. Tempel satu atau beberapa API key, satu per baris. Alternatif untuk Gemini lama, pilih Atur otomatis pada kartu kuncinya. Periksa paket gratis dan konfirmasikan, lalu klik Tes & simpan.
3. Supergate mengenali Gemini, Groq dan OpenRouter. Tambah cepat dan Atur otomatis membaca katalog aktual, mendahulukan model dengan dukungan generasi teks, melewati kandidat non-chat yang terdeteksi, lalu menguji hingga tiga kandidat sesuai urutan provider. OpenRouter dibatasi ke varian gratis dalam mode ini. Pilih model tersedia untuk seluruh provider yang tersimpan.
4. Tes mengirim pesan singkat untuk memanggil tool ping. Hanya rute yang merespons yang disimpan. Respons teks mengaktifkan auto dan pool. Panggilan ping yang berhasil juga mengaktifkan coding. Atur otomatis mengganti model rute lama jika lolos. Tes memakai kuota dan dapat dikenai biaya bila billing aktif. Gateway tidak dapat memastikan paket atau harga akun.
5. Gunakan kunci aplikasi sg_ yang sudah ada untuk Playground atau OpenCode. Kunci baru dibuat di Kunci API. Kunci provider tidak digunakan langsung pada klien.

Tambah cepat memakai pengaturan kuota provider. Provider baru menggunakan mode Otomatis. Tes chat ikut dihitung. Kunci utama yang menerima HTTP 401/403 diblokir dan gateway melanjutkan ke rute berikutnya yang sesuai. Tes katalog memeriksa akses daftar model saja. Pada 429 Gemini dengan nomor proyek yang diketahui, jeda berlaku pada semua kunci dari proyek tersebut serta kunci tanpa nomor. [Google menerapkan batas per proyek](https://ai.google.dev/gemini-api/docs/rate-limits). Banyak kunci dari proyek yang sama tidak menambah jatah. Periksa [harga](https://ai.google.dev/gemini-api/docs/pricing) dan ketersediaan di akun sendiri.

Statistik kartu menghitung permintaan chat sejak pembaruan per rute, tanpa tes pengaturan. Untuk kompatibilitas tool Gemini, hingga 512 metadata thought_signature dipertahankan dalam memori dan dapat dipakai lagi selama satu jam untuk kunci aplikasi, ID tool dan model yang sama. Restart menghapus cache ini.

## Portainer lewat Git (Docker Standalone)

Pilih **Stacks → Add stack → Repository**. Untuk stack yang sudah ada, pilih **Edit stack settings**.

| Pengaturan | Nilai |
|---|---|
| Repository URL | `https://github.com/theboynewbie/SUPERGATE.git` |
| Repository reference | `refs/heads/main` |
| Compose path | `docker-compose.yml` |

Isi **ADMIN_USERNAME**, **ADMIN_PASSWORD** dan **MASTER_KEY**. Untuk instalasi baru buat MASTER_KEY dengan `openssl rand -hex 32`. Simpan kunci ini untuk pemulihan database.

Pilih **Deploy the stack** atau **Pull and redeploy**. Compose membangun image dari Dockerfile di repo. Server memerlukan akses ke Docker Hub dan PyPI. Jika Portainer tidak mendukung build dari Git, gunakan cara manual di bawah.

Port 4010 hanya dibuka di localhost secara default. Dari laptop jalankan `ssh -N -L 4010:127.0.0.1:4010 user@IP_SERVER` lalu buka http://127.0.0.1:4010. Cek status di http://127.0.0.1:4010/health.

## Alternatif dengan image lokal dan portainer.yml
Jalankan di server Docker yang dikelola Portainer.

```bash
git clone https://github.com/theboynewbie/SUPERGATE.git
cd SUPERGATE
docker build -t supergate:3.5.2 .
```

Lanjutkan ke langkah 3 dengan file portainer.yml dari repo ini. Langkah 1 dan 2 adalah alternatif jika kamu memakai paket ZIP terpisah.

## Portainer Docker Standalone

1. Pilih environment Docker Standalone. Buka Images → Build a new image → Upload. Nama image harus supergate:3.5.2. Jika memakai Upload, buat arsip build tar.gz dari sumber 3.5.2 dengan Dockerfile di root. Gunakan metode Git atau CLI di bawah jika lebih mudah. Build memerlukan akses image python:3.12-slim dan paket PyPI. Ini arsip build, bukan berkas Import Image.
2. Alternatif dari direktori kode sumber di server jika menu build tidak tersedia, jalankan docker build -t supergate:3.5.2 .
3. Di environment yang sama pilih Stacks → Add stack → Upload. Nama supergate. Unggah portainer.yml. Matikan opsi menarik image terbaru jika ada.
4. Isi ADMIN_USERNAME, ADMIN_PASSWORD dan MASTER_KEY seperti pada bagian Portal admin.
5. Klik Deploy the stack. Tunggu status healthy. Dari laptop jalankan ssh -N -L 4010:127.0.0.1:4010 user@IP_SERVER dan biarkan aktif. Buka http://127.0.0.1:4010 dan masuk dengan username serta password. Untuk akses jaringan privat, BIND_IP dapat diisi IP VPN server. Pakai HTTPS untuk akses di luar tunnel. Hindari akses publik langsung. Untuk reverse proxy pada host, teruskan ke 127.0.0.1:4010 dan matikan buffering SSE.
6. Di Provider pilih Tambah manual, isi kunci dan klik Cek koneksi & ambil model. Pilih ID model chat atau isi manual. Simpan. Di Kuota pool → Atur isi batas dan beri label Gratis hanya jika tarif sudah diperiksa. Untuk OpenCode centang dukungan coding jika tersedia. Buat kunci aplikasi dan salin sekali. Isi Base URL klien dengan http://127.0.0.1:4010/v1 dan gunakan kunci sg_... sebagai API key.

## Contoh Bash
```bash
read -rsp "API key aplikasi? " KEY
curl -sS http://127.0.0.1:4010/v1/models -H "Authorization: Bearer $KEY"
curl -sS http://127.0.0.1:4010/v1/chat/completions \
 -H "Authorization: Bearer $KEY" -H 'Content-Type: application/json' \
 -d '{"model":"pool","messages":[{"role":"user","content":"Halo!"}]}'
unset KEY
```

## Perilaku
- auto mengikuti strategi rotasi antar-kunci atau prioritas kunci utama lalu mencoba rute aktif lain pada HTTP 402, 408, 429, 5xx atau gangguan koneksi sebelum streaming. Model spesifik membatasi percobaan ke rute dengan ID model sama. Setiap aplikasi punya akses ke semua rute yang diizinkan secara global. Prompt bisa diterima beberapa provider dan dikenai biaya berulang. Tidak ada batas biaya.
- Kuota dihitung per panggilan chat yang mendapat rute, termasuk kegagalan. Statistik mencatat tiap percobaan ke provider, menyimpan metadata selama 30 hari dengan pembersihan saat chat. Token bernilai 0 bila usage tidak tersedia, terutama untuk streaming. Prompt dan jawaban tidak ditulis ke database.
- Untuk satu admin dan satu replika. Cadangkan volume supergate_data saat container berhenti dan simpan MASTER_KEY terpisah. Jangan hapus volume saat upgrade.
- Untuk tes simulasi, instal requirements.txt di Python 3.12 dan jalankan `python test.py`, `python test_rotation.py`, `python test_quota.py`, `python test_monitor.py` dan `python test_failover_payloads.py`. Tes memakai SQLite dalam memori dan provider simulasi.

## Hanya jika memindahkan data ke stack dengan nama berbeda
Hentikan stack lama dan cadangkan volume datanya. Pertahankan MASTER_KEY dan kredensial admin. Untuk menggunakan volume lama pada stack baru, ganti bagian volumes paling bawah dengan konfigurasi berikut dan sesuaikan nama volume dengan yang tampil di Portainer.

```yaml
volumes:
  data:
    external: true
    name: NAMA_VOLUME_LAMA
```

Isi variabel DB_FILE dengan nama file .db lama di volume tersebut, tanpa /data/. Jangan jalankan kedua stack bersamaan. Kunci aplikasi lama tetap bisa digunakan dengan database yang sama. Kunci baru berawalan sg_. Jika aplikasi membaca header provider, gunakan X-Supergate-Provider.

## Upgrade dari Supergate 1.0 atau 2.0
Build image supergate:3.5.2. Cadangkan volume saat stack berhenti. Edit stack Supergate yang sama, ubah tag image ke 3.5.2 dan pertahankan semua variabel, volume dan nama database. Tabel baru otomatis dibuat saat aplikasi mulai. Untuk upgrade dari 1.0, hitungan provider dimulai dari nol saat upgrade. Sesuaikan batas hari pertama dengan kuota yang masih tersedia. Riwayat dan kuota aplikasi tetap ada.

## Kuota otomatis dan adaptif

Di **Kuota pool → Atur**, pilihan mode berlaku untuk seluruh rute provider, termasuk akses langsung dan auto. Kuota kunci aplikasi tetap terpisah. Batas harian lokal tidak menjamin layanan gratis. Pertahankan mode gratis dan periksa pembatasan biaya di akun provider.

* **Otomatis** menggunakan data permintaan harian bila tersedia. [Groq](https://console.groq.com/docs/rate-limits) menyediakan limit, sisa dan waktu pemulihan lewat header chat. [OpenRouter](https://openrouter.ai/docs/api/reference/limits) memberikan pemakaian dan batas model gratis lewat kolom `free_model_daily_requests` di `/key`. Supergate memeriksanya saat membaca katalog dan menyegarkan data di latar belakang saat chat jika data sudah berumur satu menit atau mendekati habis. Tombol Tes di kartu OpenRouter juga menyegarkan data. Saldo kredit dan batas token tidak dikonversi menjadi jumlah permintaan.
* **Adaptif** menghitung percobaan lokal dan mengikuti respons 429 tanpa batas harian buatan. Rute otomatis beralih ke perilaku ini jika data tidak ada atau kedaluwarsa. Untuk [Gemini](https://ai.google.dev/gemini-api/docs/rate-limits), isi nomor proyek agar jeda berlaku pada proyek yang benar. Supergate membaca Retry-After atau RetryInfo dari Google. Tanpa petunjuk, jeda chat meningkat dari 60 detik sampai 16 menit untuk 429 beruntun. Setelah jeda, rute dapat dicoba kembali.
* **Manual** menerapkan batas harian dan RPM lokal per provider atau per proyek Gemini. Batas aktual provider tetap berlaku.

Angka otomatis adalah estimasi dari laporan terakhir dan pemakaian berikutnya. Aktivitas di luar gateway dapat mengubah sisa sebenarnya. Total hanya memasukkan batas terukur dan manual. Untuk Groq dan OpenRouter, gunakan **label akun** yang sama bagi key satu akun dan label berbeda hanya untuk alokasi independen. Tanpa label, key satu provider dikelompokkan bersama. Untuk beberapa model Groq dalam satu akun, ringkasan mengambil satu model dengan sisa terbesar agar alokasi bersama tidak dihitung ganda. Setelah mengubah label, gunakan chat Groq atau Tes OpenRouter untuk memperoleh data baru.

**Upgrade** — Cadangkan volume sebelum membangun ulang image dari Dockerfile terbaru, termasuk quota.py. Versi lama tidak mencatat asal batas 100. Saat migrasi, 100 permintaan per hari dengan RPM 0 pada provider dengan anggota gratis saja dianggap bawaan dan dialihkan ke Otomatis. Jika dulu sengaja memilih 100, pilih Manual dan simpan kembali. Batas khusus lain dipertahankan. Aturan migrasi hanya berlaku sekali. Untuk menguji tanpa API key, jalankan `python test.py` dan `python test_quota.py`.

## Memakai pool di OpenCode
1. Di Provider tambahkan rute. Di Kuota pool → Atur pilih status tarif sesuai akun, pilih mode kuota, lalu isi batas harian dan RPM bila memakai Manual. Centang coding hanya untuk model yang sudah diuji dengan tool calling. Rute manual awalnya di luar pool.
2. Di Strategi pilih pemakaian relatif terendah, bergiliran antarprovider, atau urutan tambah. Model pool menggunakan seluruh anggota yang diizinkan. Model coding hanya memakai anggota bertanda coding. Keduanya mendahulukan label gratis. Rute berbayar perlu diaktifkan secara eksplisit di Strategi.
3. Gabungkan isi opencode.json dengan konfigurasi OpenCode yang ada. Tetapkan SUPERGATE_API_KEY di lingkungan OpenCode. Gunakan tunnel jika server terpisah. Pastikan kuota harian kunci aplikasi cukup untuk pemakaian gabungan. Untuk afinitas opsional gunakan strategi persentase dan kirim header X-Supergate-Session dengan ID stabil per sesi. Header harus diberikan klien. Saat rute pilihan kembali tersedia sesi bisa beralih lagi.
4. Saat mode gratis global dimatikan, model auto dan pemilihan ID model langsung tetap dapat memakai rute berbayar atau di luar pool. Jika sama sekali tidak mau biaya, nonaktifkan rute berbayar di Provider dan batasi belanja di akun provider. Label manual tidak memeriksa harga. Semua kunci aplikasi dapat memilih model langsung.
5. Pada mode Manual, batas lokal dihitung per proyek Gemini atau per provider lain. Setiap percobaan termasuk gagal mengurangi jatah provider. Reset harian 00.00 UTC. RPM dibatasi selama 60 detik. TPM bersifat informatif dari usage pada permintaan yang dimulai dalam 60 detik terakhir. Dashboard diperbarui tiap 10 detik saat terlihat. Setelah 429, jeda mengikuti petunjuk provider atau riwayat pembatasan. Jeda juga berlaku untuk 402, 408, gangguan koneksi dan 5xx. Bila seluruh rute kehabisan kapasitas sebelum permintaan, API mengembalikan 429.

## Kebijakan baru v2.1
Mode gratis global aktif saat pertama memasang versi 2.1, termasuk upgrade. Rute tanpa label atau berlabel berbayar tidak akan menerima chat sampai Anda memberi label Gratis atau mematikan mode ini di dashboard. Periksa kembali tarif rute lama. Batasi belanja di akun provider. Permintaan yang sudah berjalan tidak dibatalkan saat mode diubah. Untuk mengaktifkan fallback berbayar di pool, matikan mode global lalu izinkan rute berbayar di Strategi.

Provider → Tes membaca katalog /models (Gemini menggunakan API native dengan paginasi) dan juga /key untuk OpenRouter. Akses katalog tidak menjamin izin chat dan tidak semua model katalog mendukung chat. Uji dengan kunci aplikasi di Playground. Pesan diteruskan seperti permintaan API biasa, termasuk penggunaan kuota. Health check provider menggunakan tombol cek dan status HTTP chat terakhir, tanpa polling ke layanan eksternal. Kolom Header provider menampilkan nilai rate limit yang tersedia pada respons terakhir. Batas /models bisa berbeda dari chat. Tidak ada sinkronisasi otomatis saldo. Tanpa data kuota, mode Otomatis memakai perilaku adaptif.

Contoh opencode.json membatasi provider ke Supergate dan mengarahkan model kecil ke coding juga. Sesuaikan enabled_providers jika ingin memakai provider lain. Rahasiakan kunci di variabel lingkungan. Uji dengan proyek non-sensitif karena pesan, konteks kode dan hasil tool diteruskan ke provider yang dipilih.
```bash
read -rsp 'Kunci aplikasi Supergate? ' SUPERGATE_API_KEY
export SUPERGATE_API_KEY
opencode run -m supergate/coding 'Jawab OK'
```

Pengujian tambahan dari direktori sumber menggunakan provider lokal simulasi pada port 14011 dan gateway 4010. Jalankan saat kedua port kosong. Gunakan OPENCODE_BIN=/path/to/opencode python integration.py untuk pengujian CLI. Untuk UI gunakan python integration.py --ui dengan Playwright dan /usr/bin/chromium di lingkungan pengujian terisolasi.

## Google Cloud Monitoring untuk Gemini (opsional)

Panel di **Provider** dan **Kuota pool** membaca [metrik Service Runtime](https://docs.cloud.google.com/monitoring/api/metrics_gcp_p_z) di proyek yang dipetakan. Ketersediaan metrik bergantung pada Google. Periksa di Metrics Explorer dengan resource Consumer Quota dan service `generativelanguage.googleapis.com`. Bila data tidak tersedia, cek [AI Studio](https://aistudio.google.com/rate-limit). Routing adaptif tetap berjalan tanpa Monitoring.

1. Catat **Project number** dan **Project ID** asli dari Google Cloud Console. Isi nomor pada setiap kunci di Provider → Proyek. Gunakan nomor yang sama untuk semua key dalam satu proyek.
2. Aktifkan Cloud Monitoring API. Gunakan identitas server yang memiliki peran Monitoring Viewer (`roles/monitoring.viewer`) di setiap proyek sasaran. Untuk izin khusus, metode [timeSeries.list](https://docs.cloud.google.com/monitoring/api/ref_v3/rest/v3/projects.timeSeries/list) memerlukan `monitoring.timeSeries.list`. Integrasi meminta scope baca monitoring.read.
3. Tambahkan variabel stack Portainer `GEMINI_MONITORING_PROJECTS`. Contoh dua proyek fiktif adalah `123456789012=demo-gemini-a,234567890123=demo-gemini-b`. Periksa setiap pasangan karena Supergate tidak memverifikasi hubungan antara key dan proyek. Tanpa pemetaan, integrasi nonaktif.
4. Gunakan [Application Default Credentials](https://cloud.google.com/docs/authentication/application-default-credentials), idealnya identitas yang terpasang pada server atau Workload Identity Federation. Jika memakai file kredensial tepercaya pada VPS, aktifkan dua baris komentar untuk GOOGLE_APPLICATION_CREDENTIALS dan bind mount read-only dalam YAML. Sesuaikan jalur host. Pastikan UID 10001 dapat membaca file dan berikan akses hanya kepada pihak yang memerlukan. Jangan masukkan JSON ke Git, isi stack, dashboard atau chat.
5. Bangun ulang image dari Dockerfile terbaru dan redeploy dengan volume data serta MASTER_KEY yang sama. Jika menggunakan portainer.yml dengan pull_policy never, pastikan image yang dibangun sudah tersedia pada node tujuan. Buka Provider dan tunggu pembaruan dashboard. Data disimpan di memori selama lima menit. Setelah mengubah konfigurasi, buat ulang container.

Supergate mencoba `quota/ratev2/limit` dan `quota/ratev2/net_usage`, kemudian metrik klasik `quota/limit` dan `quota/rate/net_usage` jika perlu. Angka windowed adalah sampel terakhir. Pemakaian klasik dijumlahkan sejak tengah malam waktu Pasifik. Jika metrik tidak dapat dipasangkan dengan aman, pemakaian agregat dan batas per model ditampilkan terpisah. Sampel dapat terlambat beberapa menit dan batas diperbarui lebih jarang. Panel ini bersifat informatif dan tidak menggandakan kuota pool atau menghentikan trafik. Uji lokal dengan `python test_monitor.py`.
