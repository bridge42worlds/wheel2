#include "config.h"

static bool valid_bits(long b) {
  return b == 32 || b == 64 || b == 128 || b == 256 || b == 512 || b == 1024 || b == 2048;
}

// "1,2,3" — номера по порядку
static bool parse_ids(const char* val, uint8_t* ids, int& n) {
  n = 0;
  for (const char* p = val; *p;) {
    char* e = nullptr;
    long id = strtol(p, &e, 10);
    if (e == p || id < 1 || id > 255 || n >= MAX_GROUP) return false;
    ids[n++] = (uint8_t)id;
    p = e;
    if (*p == ',') ++p;
    else if (*p) return false;
  }
  return true;
}

// "68ee8f51a018,68ee8f51ae20" — MAC по порядку
static bool parse_macs(const char* val, uint8_t (*macs)[6], int& n) {
  n = 0;
  for (const char* p = val; *p;) {
    if (n >= MAX_GROUP) return false;
    for (int k = 0; k < 6; ++k) {
      char h[3] = {p[0], p[0] ? p[1] : 0, 0};
      char* e = nullptr;
      long b = strtol(h, &e, 16);
      if (!h[0] || !h[1] || *e) return false;
      macs[n][k] = (uint8_t)b;
      p += 2;
    }
    ++n;
    if (*p == ',') ++p;
    else if (*p) return false;
  }
  return true;
}

bool same_work(const GenConfig& a, const GenConfig& b) {
  return a.nbh==b.nbh && a.rb==b.rb && (!a.rb || (a.wa==b.wa && a.ohz==b.ohz && a.rr==b.rr && a.wo==b.wo)) &&
         a.src == b.src && a.raw == b.raw && a.xf == b.xf && a.rw == b.rw && a.sq == b.sq && a.tc == b.tc && a.p3 == b.p3 && a.hs == b.hs && a.nx == b.nx && a.vl == b.vl && a.vm == b.vm && a.det == b.det && a.bits == b.bits && a.nb == b.nb && a.all == b.all && a.td == b.td &&
         a.mode == b.mode && a.ng == b.ng && memcmp(a.grp, b.grp, sizeof a.grp) == 0 &&
         a.emitMbps == b.emitMbps && a.nrate == b.nrate && a.has_gmac == b.has_gmac && memcmp(a.gmac, b.gmac, sizeof a.gmac) == 0 &&
         a.kmax == b.kmax && a.pre == b.pre && a.cpu == b.cpu && a.dc == b.dc &&
         a.gv == b.gv && a.rk == b.rk && a.pw == b.pw &&
         a.role == b.role && a.sm == b.sm && a.sf == b.sf && a.cf == b.cf && a.nbg == b.nbg &&
         a.sh == b.sh && a.bgr == b.bgr && a.ss == b.ss && a.sg == b.sg && a.ba == b.ba &&
         memcmp(a.bg, b.bg, sizeof a.bg) == 0 && a.has_bmac == b.has_bmac &&
         memcmp(a.bmac, b.bmac, sizeof a.bmac) == 0;
}

bool soft_differs(const GenConfig& a, const GenConfig& b) {
  return a.tmax != b.tmax || a.txp != b.txp || a.ping != b.ping || a.hb != b.hb || a.led != b.led || a.tp != b.tp ||
         a.tl != b.tl || a.tq != b.tq || a.rmm != b.rmm || a.afs != b.afs || a.avg != b.avg || a.pl != b.pl ||
         a.dur != b.dur || a.ro != b.ro || a.rt != b.rt || a.seg != b.seg || a.win != b.win || a.wo != b.wo || a.fm != b.fm ||
         a.mg != b.mg || a.kn != b.kn || a.pp != b.pp || a.va != b.va || a.ea != b.ea || a.wd != b.wd ||
         a.pc != b.pc || memcmp(a.cb, b.cb, sizeof a.cb) != 0 ||
         a.vn != b.vn || a.vj != b.vj || a.vr != b.vr || a.vs != b.vs || a.vc != b.vc || a.gw != b.gw || a.gt != b.gt || a.ve != b.ve;
}

bool parse_config(const char* line, const GenConfig& cur, GenConfig& out, char* err, size_t errlen) {
  if (strncmp(line, "CFG ", 4) != 0) {
    snprintf(err, errlen, "not a CFG line");
    return false;
  }
  long cid = -1, src = cur.src, bits = cur.bits, nb = cur.nb, all = cur.all, td = cur.td;
  long er=cur.emitMbps;
  long tmax = cur.tmax, mode = cur.mode, nrate = cur.nrate, run = cur.run;
  long kmax = cur.kmax, pre = cur.pre, cpu = cur.cpu, txp = cur.txp, ping = cur.ping, led = cur.led, tp = cur.tp;
  long role = cur.role, sm = cur.sm, sf = cur.sf, cf = cur.cf, sh = cur.sh, bgr = cur.bgr, ss = cur.ss;
  long tl = cur.tl, tq = cur.tq, rmm = cur.rmm, afs = cur.afs, avg = cur.avg, pl = cur.pl, dc = cur.dc;
  long gv = cur.gv, rk = cur.rk, pw = cur.pw, raw = cur.raw, hb = cur.hb, dur = cur.dur, ro = cur.ro, rt = cur.rt,
       sg = cur.sg, xf = cur.xf, rw = cur.rw, sq = cur.sq, sx = cur.sx, det = cur.det, seg = cur.seg, tc = cur.tc;
  long nbh=cur.nbh, rb=cur.rb, rr=cur.rr, wa=cur.wa, ohz=cur.ohz;
  long p3 = cur.p3, win = cur.win, wo = cur.wo, fm = cur.fm, mg = cur.mg, kn = cur.kn, pp = cur.pp, ea = cur.ea, wd = cur.wd, pc = cur.pc, hs = cur.hs, nx = cur.nx;
  long cb[2][3];
  for (int i = 0; i < 2; ++i)
    for (int j = 0; j < 3; ++j) cb[i][j] = cur.cb[i][j];
  long va = cur.va;
  long vl = cur.vl, vm = cur.vm, vn = cur.vn, vj = cur.vj, vr = cur.vr, vs = cur.vs, vc = cur.vc, gw = cur.gw, gt = cur.gt, ve = cur.ve;
  uint64_t ba = cur.ba;
  bool bad_ba = false;
  int nbg = cur.nbg;
  uint8_t bg[MAX_GROUP];
  memcpy(bg, cur.bg, sizeof bg);
  bool bad_bg = false;
  uint8_t bmac[MAX_GROUP][6];
  memcpy(bmac, cur.bmac, sizeof bmac);
  bool has_bmac = cur.has_bmac;
  int nbm = has_bmac ? cur.nbg : 0;
  bool bad_bm = false;
  int ng = cur.ng;
  uint8_t grp[MAX_GROUP];
  memcpy(grp, cur.grp, sizeof grp);
  bool bad_grp = false;
  uint8_t gmac[MAX_GROUP][6];
  memcpy(gmac, cur.gmac, sizeof gmac);
  bool has_gmac = cur.has_gmac;
  int ngm = has_gmac ? cur.ng : 0;
  bool bad_gm = false;
  static char buf[1280];             // два списка по 16 MAC; зовёт только задача связи
  strlcpy(buf, line + 4, sizeof buf);
  char* save = nullptr;
  for (char* tok = strtok_r(buf, " \r\n", &save); tok; tok = strtok_r(nullptr, " \r\n", &save)) {
    char* eq = strchr(tok, '=');
    if (!eq) continue;
    *eq = 0;
    const char* val = eq + 1;
    long v = strtol(val, nullptr, 10);
    if      (!strcmp(tok, "cid"))  cid = (long)strtoul(val, nullptr, 10);
    else if (!strcmp(tok, "src"))  src = v;
    else if (!strcmp(tok, "bits")) bits = v;
    else if (!strcmp(tok, "nb"))   nb = v;
    else if (!strcmp(tok, "all"))  all = v;
    else if (!strcmp(tok, "td"))   td = v;
    else if (!strcmp(tok, "tmax")) tmax = v;
    else if (!strcmp(tok, "mode")) mode = v;
    else if (!strcmp(tok,"er")) er=v;
    else if (!strcmp(tok, "nr"))   nrate = v;
    else if (!strcmp(tok, "run"))  run = v;
    else if (!strcmp(tok, "k"))    kmax = v;
    else if (!strcmp(tok, "pre"))  pre = v;
    else if (!strcmp(tok, "cpu"))  cpu = v;
    else if (!strcmp(tok, "txp"))  txp = v;
    else if (!strcmp(tok, "ping")) ping = v;
    else if (!strcmp(tok, "hb"))   hb = v;
    else if (!strcmp(tok, "dur"))  dur = v;
    else if (!strcmp(tok, "ro"))   ro = v;
    else if (!strcmp(tok, "rt"))   rt = v;
    else if (!strcmp(tok, "sg"))   sg = v;
    else if (!strcmp(tok, "led"))  led = v;
    else if (!strcmp(tok, "tp"))   tp = v;
    else if (!strcmp(tok, "role")) role = v;
    else if (!strcmp(tok, "sm"))   sm = v;
    else if (!strcmp(tok, "sf"))   sf = v;
    else if (!strcmp(tok, "cf"))   cf = v;
    else if (!strcmp(tok, "sh"))   sh = v;
    else if (!strcmp(tok, "bgr"))  bgr = v;
    else if (!strcmp(tok, "ss"))   ss = v;
    else if (!strcmp(tok, "tl"))   tl = v;
    else if (!strcmp(tok, "tq"))   tq = v;
    else if (!strcmp(tok, "rmm"))  rmm = v;
    else if (!strcmp(tok, "afs"))  afs = v;
    else if (!strcmp(tok, "avg"))  avg = v;
    else if (!strcmp(tok, "pl"))   pl = v;
    else if (!strcmp(tok, "dc"))   dc = v;
    else if (!strcmp(tok, "gv"))   gv = v;
    else if (!strcmp(tok, "rk"))   rk = v;
    else if (!strcmp(tok, "pw"))   pw = v;
    else if (!strcmp(tok, "raw"))  raw = v;
    else if (!strcmp(tok, "xf"))   xf = v;
    else if (!strcmp(tok, "rw"))   rw = v;
    else if (!strcmp(tok, "sq"))   sq = v;
    else if (!strcmp(tok, "tc"))   tc = v;
    else if (!strcmp(tok, "sx"))   sx = v;
    else if (!strcmp(tok, "det"))  det = v;
    else if (!strcmp(tok, "seg"))  seg = v;
    else if (!strcmp(tok, "p3"))   p3 = v;
    else if (!strcmp(tok,"nbh") || !strcmp(tok,"rb") || !strcmp(tok,"rr") || !strcmp(tok,"wa") || !strcmp(tok,"ohz")) {
      if (!*val || strspn(val,"0123456789")!=strlen(val)) { snprintf(err,errlen,"bad turns field"); return false; }
      if (!strcmp(tok,"nbh")) nbh=v;
      else if (!strcmp(tok,"rb")) rb=v;
      else if (!strcmp(tok,"rr")) rr=v;
      else if (!strcmp(tok,"wa")) wa=v;
      else ohz=v;
    }
    else if (!strcmp(tok, "win"))  win = v;
    else if (!strcmp(tok, "wo"))   wo = v;
    else if (!strcmp(tok, "fm"))   fm = v;
    else if (!strcmp(tok, "mg"))   mg = v;
    else if (!strcmp(tok, "kn"))   kn = v;
    else if (!strcmp(tok, "pp"))   pp = v;
    else if (!strcmp(tok, "va"))   va = v;
    else if (!strcmp(tok, "ea"))   ea = v;
    else if (!strcmp(tok, "wd"))   wd = v;
    else if (!strcmp(tok, "pc"))   pc = v;
    else if (!strcmp(tok, "hs"))   hs = v;
    else if (!strcmp(tok, "nx"))   nx = v;
    else if (tok[0] == 'c' && (tok[1] == '0' || tok[1] == '1') && tok[2] >= 'x' && tok[2] <= 'z' && !tok[3])
      cb[tok[1] - '0'][tok[2] - 'x'] = v;   // сдвиг нуля датчика окон: c0x … c1z, 0,1 мg
    else if (!strcmp(tok, "vl"))   vl = v;
    else if (!strcmp(tok, "vm"))   vm = v;
    else if (!strcmp(tok, "vn"))   vn = v;
    else if (!strcmp(tok, "vj"))   vj = v;
    else if (!strcmp(tok, "vr"))   vr = v;
    else if (!strcmp(tok, "vs"))   vs = v;
    else if (!strcmp(tok, "vc"))   vc = v;
    else if (!strcmp(tok, "gw"))   gw = v;
    else if (!strcmp(tok, "gt"))   gt = v;
    else if (!strcmp(tok, "ve"))   ve = v;
    else if (!strcmp(tok, "gm")) { has_gmac = true; bad_gm |= !parse_macs(val, gmac, ngm); }
    else if (!strcmp(tok, "grp")) { memset(grp, 0, sizeof grp); bad_grp |= !parse_ids(val, grp, ng); }
    else if (!strcmp(tok, "bm"))  { has_bmac = true; bad_bm |= !parse_macs(val, bmac, nbm); }
    else if (!strcmp(tok, "bg"))  { memset(bg, 0, sizeof bg); bad_bg |= !parse_ids(val, bg, nbg); }
    else if (!strcmp(tok, "ba")) {     // чьи простые поглощать: номера авторов; пусто — всех
      uint8_t ids[MAX_GROUP];
      int n = 0;
      bad_ba |= !parse_ids(val, ids, n);
      ba = 0;
      for (int i = 0; i < n; ++i) {
        if (ids[i] < 64) ba |= 1ULL << ids[i];
        else bad_ba = true;
      }
    }
  }
  if (cid <= 0)                            snprintf(err, errlen, "cid missing");
  else if (src <= 0 || (src & ~SRC_MASK))  snprintf(err, errlen, "bad src=%ld", src);
  else if (!valid_bits(bits))              snprintf(err, errlen, "bad bits=%ld", bits);
  else if (nb < 1 || nb > MAX_BASES)       snprintf(err, errlen, "bad nb=%ld", nb);
  else if (td < 0 || td > 20000)           snprintf(err, errlen, "bad td=%ld", td);
  else if (tmax < 40 || tmax > 75)         snprintf(err, errlen, "bad tmax=%ld", tmax);
  else if (mode != MODE_SOLO && mode != MODE_GROUP) snprintf(err, errlen, "bad mode=%ld", mode);
  else if (bad_grp)                        snprintf(err, errlen, "bad grp");
  else if (er!=0 && er!=1 && er!=6 && er!=24) snprintf(err,errlen,"bad er");
  else if (nrate < 0 || nrate > 2)         snprintf(err, errlen, "bad nr=%ld", nrate);
  else if (bad_gm || (has_gmac && ngm != ng)) snprintf(err, errlen, "bad gm");
  else if (mode == MODE_GROUP && ng < 1)   snprintf(err, errlen, "grp missing");
  else if (kmax < 4 || kmax > 64)          snprintf(err, errlen, "bad k=%ld", kmax);
  else if (cpu != 80 && cpu != 160 && cpu != 240) snprintf(err, errlen, "bad cpu=%ld", cpu);
  else if (txp < 2 || txp > 20)            snprintf(err, errlen, "bad txp=%ld", txp);
  else if (ping != 0 && (ping < 10 || ping > 200)) snprintf(err, errlen, "bad ping=%ld", ping);   // 0 — без пинга
  else if (hb < 1 || hb > 20)              snprintf(err, errlen, "bad hb=%ld", hb);
  else if (dur < 0 || dur > 7200)          snprintf(err, errlen, "bad dur=%ld", dur);
  else if (ro && !dur)                     snprintf(err, errlen, "ro needs dur");
  else if (seg && (seg < 5 || seg > 120 || !dur)) snprintf(err, errlen, "bad seg=%ld (5..120, with dur)", seg);   // без срока агент не вернулся бы в эфир
  else if (tp < 500 || tp > 5000)          snprintf(err, errlen, "bad tp=%ld", tp);
  else if (role < ROLE_A || role > ROLE_M) snprintf(err, errlen, "bad role=%ld", role);
  else if (afs != 2 && afs != 4 && afs != 8 && afs != 16) snprintf(err, errlen, "bad afs=%ld", afs);
  else if (avg != 1 && avg != 2 && avg != 4 && avg != 8) snprintf(err, errlen, "bad avg=%ld", avg);
  else if (sm < SM_SILENT || sm > SM_SHAM) snprintf(err, errlen, "bad sm=%ld", sm);
  else if (sf < SF_HASH || sf > SF_PERM)   snprintf(err, errlen, "bad sf=%ld", sf);
  else if (cf < 0 || cf > 3)               snprintf(err, errlen, "bad cf=%ld", cf);   // 3 — только пинг, без CSI (опыт)
  else if (bgr < 0 || bgr > 200)           snprintf(err, errlen, "bad bgr=%ld", bgr);
  else if (ss < 0 || ss > 16)              snprintf(err, errlen, "bad ss=%ld", ss);
  else if (rt < 0 || rt > 1)               snprintf(err, errlen, "bad rt=%ld", rt);
  else if (sg < 0 || sg > 1)               snprintf(err, errlen, "bad sg=%ld", sg);
  else if (tl < TL_NORMAL || tl > TL_QUIET) snprintf(err, errlen, "bad tl=%ld", tl);
  else if (tq < 0 || tq > 65535)           snprintf(err, errlen, "bad tq=%ld", tq);
  else if (rmm < 50 || rmm > 2000)         snprintf(err, errlen, "bad rmm=%ld", rmm);
  else if (pl < 0 || pl > 1)               snprintf(err, errlen, "bad pl=%ld", pl);
  else if (dc < 0 || dc > 1)               snprintf(err, errlen, "bad dc=%ld", dc);
  else if (gv < 0 || gv > 2)               snprintf(err, errlen, "bad gv=%ld", gv);
  else if (rk < 1 || rk > 16)              snprintf(err, errlen, "bad rk=%ld", rk);
  else if (pw < 0 || pw > 5000)            snprintf(err, errlen, "bad pw=%ld", pw);
  else if (raw < 0 || raw > 4)             snprintf(err, errlen, "bad raw=%ld", raw);
  else if (xf < 2 || xf > 16)              snprintf(err, errlen, "bad xf=%ld", xf);
  else if (rw < 1 || rw > 4)               snprintf(err, errlen, "bad rw=%ld", rw);
  else if (sq < 0 || sq > 1)               snprintf(err, errlen, "bad sq=%ld", sq);
  else if (tc < 0 || tc > 1)               snprintf(err, errlen, "bad tc=%ld", tc);
  else if (sx < 0 || sx > 1)               snprintf(err, errlen, "bad sx=%ld", sx);
  else if (det < 0 || det > 65535)         snprintf(err, errlen, "bad det=%ld", det);
  else if (det && role == ROLE_A && (mode != MODE_SOLO || dc || bits < 128))   // B, S, M кандидатов не делают
                                           snprintf(err, errlen, "det: solo, dc=0, bits>=128");
  else if (p3 < 0 || p3 > 2)               snprintf(err, errlen, "bad p3=%ld", p3);
  else if (p3 && (role != ROLE_A || mode != MODE_SOLO || bits != 256 || det))   // окна: каждый сам, 256 бит
                                           snprintf(err, errlen, "p3: role A, solo, bits=256, det=0");
  else if(nbh!=0 && nbh!=1) snprintf(err,errlen,"bad nbh");
  else if (rb<0 || rb>200 || rr<1 || rr>1000000 || wa<1 || wa>3600 ||
           (ohz!=200 && ohz!=500 && ohz!=1000)) snprintf(err,errlen,"bad turns range");
#ifndef WHEEL_TURNS
  else if (rb) snprintf(err,errlen,"turns firmware required");
#endif
  else if (rb && (cid==0 || p3!=1 || vl || hs || nx!=1 || pc || dc || tl || wa*rb*ohz>3600L*90000L))
    snprintf(err,errlen,"turns mode or memory limit");
  else if (win < 5 || win > 120)           snprintf(err, errlen, "bad win=%ld (5..120)", win);
  else if (wo < -60 || wo > 60)            snprintf(err, errlen, "bad wo=%ld (-60..60)", wo);
  else if (fm < 0 || fm > 1)               snprintf(err, errlen, "bad fm=%ld", fm);
  else if (mg < 0 || mg > 1)               snprintf(err, errlen, "bad mg=%ld", mg);
  else if (kn < 0 || kn > 24)              snprintf(err, errlen, "bad kn=%ld (0..24)", kn);
  else if (pp < 5 || pp > 90)              snprintf(err, errlen, "bad pp=%ld (5..90)", pp);
  else if (va < 0 || va > 2)               snprintf(err, errlen, "bad va=%ld", va);
  else if (ea && (ea < 20 || ea > 600))    snprintf(err, errlen, "bad ea=%ld (0, 20..600)", ea);
  else if (wd && (wd < 3 || wd > 200))     snprintf(err, errlen, "bad wd=%ld (0, 3..200)", wd);
  else if (pc < 0 || pc > 1)               snprintf(err, errlen, "bad pc=%ld", pc);
  else if (hs < 0 || hs > 1)               snprintf(err, errlen, "bad hs=%ld", hs);
  else if (nx < 1 || nx > 7)               snprintf(err, errlen, "bad nx=%ld (1..7)", nx);
  else if (cb[0][0] < -2000 || cb[0][0] > 2000 || cb[0][1] < -2000 || cb[0][1] > 2000 || cb[0][2] < -2000 ||
           cb[0][2] > 2000 || cb[1][0] < -2000 || cb[1][0] > 2000 || cb[1][1] < -2000 || cb[1][1] > 2000 ||
           cb[1][2] < -2000 || cb[1][2] > 2000) snprintf(err, errlen, "bad c0x..c1z (-2000..2000)");
  else if (vl < 0 || vl > 2 || vm < 0 || vm > 1) snprintf(err, errlen, "bad vl/vm");
  else if (vl && ng < 1)                   snprintf(err, errlen, "vl: grp missing");   // слоты залпа — по списку grp
  else if (vl && !vm && role == ROLE_A && !p3) snprintf(err, errlen, "vl needs p3");
  else if (vn < 1 || vn > 200)             snprintf(err, errlen, "bad vn=%ld (1..200)", vn);
  else if (vj < 0 || vj > 500)             snprintf(err, errlen, "bad vj=%ld (0..500)", vj);
  else if (vr < 1 || vr > 4)               snprintf(err, errlen, "bad vr=%ld (1..4)", vr);
  else if (vs < 20 || vs > 2000)           snprintf(err, errlen, "bad vs=%ld (20..2000)", vs);
  else if (vc < 0 || vc > 2)               snprintf(err, errlen, "bad vc=%ld", vc);
  else if (gw < 0 || gw > 1)               snprintf(err, errlen, "bad gw=%ld", gw);
  else if (gw && !vl)                      snprintf(err, errlen, "gw needs vl");   // без меток ведущего с роутера не уходят
  else if (gt < 5 || gt > 120)             snprintf(err, errlen, "bad gt=%ld (5..120)", gt);
  else if (ve < 0 || ve > 1)               snprintf(err, errlen, "bad ve=%ld", ve);
  else if (ve && !vl)                      snprintf(err, errlen, "ve needs vl");
  else if (bad_bg)                         snprintf(err, errlen, "bad bg");
  else if (bad_ba)                         snprintf(err, errlen, "bad ba");
  else if (bad_bm || (has_bmac && nbm != nbg)) snprintf(err, errlen, "bad bm");
  else {
    out.cid  = (uint32_t)cid;
    out.src  = (uint8_t)src;
    out.bits = (uint16_t)bits;
    out.nb   = (uint8_t)nb;
    out.all  = all != 0;
    out.td   = (uint16_t)td;
    out.tmax = (uint8_t)tmax;
    out.mode = (uint8_t)mode;
    out.ng   = (uint8_t)ng;
    out.emitMbps = (uint8_t)er;
    out.nrate = (uint8_t)nrate;
    out.run = run ? 1 : 0;
    out.kmax = (uint8_t)kmax;
    out.pre = pre ? 1 : 0;
    out.cpu = (uint16_t)cpu;
    out.txp = (uint8_t)txp;
    out.ping = (uint8_t)ping;
    out.hb = (uint8_t)hb;
    out.dur = (uint16_t)dur;
    out.ro = ro ? 1 : 0;
    out.rt = rt ? 1 : 0;
    out.sg = sg ? 1 : 0;
    out.led = led ? 1 : 0;
    out.tp = (uint16_t)tp;
    out.role = (uint8_t)role;
    out.sm = (uint8_t)sm;
    out.sf = (uint8_t)sf;
    out.cf = (uint8_t)cf;
    out.sh = sh ? 1 : 0;
    out.bgr = (uint8_t)bgr;
    out.ss = (uint8_t)ss;
    out.ba = ba;
    out.tl = (uint8_t)tl;
    out.tq = (uint16_t)tq;
    out.rmm = (uint16_t)rmm;
    out.afs = (uint8_t)afs;
    out.avg = (uint8_t)avg;
    out.pl = (uint8_t)pl;
    out.dc = (uint8_t)dc;
    out.gv = (uint8_t)gv;
    out.rk = (uint8_t)rk;
    out.pw = (uint16_t)pw;
    out.raw = (uint8_t)raw;
    out.xf = (uint8_t)xf;
    out.rw = (uint8_t)rw;
    out.sq = (uint8_t)sq;
    out.tc = (uint8_t)tc;
    out.sx = (uint8_t)sx;
    out.det = (uint16_t)det;
    out.seg = (uint8_t)seg;
    out.p3 = (uint8_t)p3;
    out.nbh=nbh; out.rb=rb; out.rr=rr; out.wa=wa; out.ohz=ohz;
    out.win = (uint8_t)win;
    out.wo = (int8_t)wo;
    out.fm = (uint8_t)fm;
    out.mg = (uint8_t)mg;
    out.kn = (uint8_t)kn;
    out.pp = (uint8_t)pp;
    out.va = (uint8_t)va;
    out.ea = (uint16_t)ea;
    out.wd = (uint8_t)wd;
    out.pc = (uint8_t)pc;
    out.hs = (uint8_t)hs;
    out.nx = (uint8_t)nx;
    for (int i = 0; i < 2; ++i)
      for (int j = 0; j < 3; ++j) out.cb[i][j] = (int16_t)cb[i][j];
    out.vl = (uint8_t)vl;
    out.vm = (uint8_t)vm;
    out.vn = (uint8_t)vn;
    out.vj = (uint16_t)vj;
    out.vr = (uint8_t)vr;
    out.vs = (uint16_t)vs;
    out.vc = (uint8_t)vc;
    out.gw = (uint8_t)gw;
    out.gt = (uint8_t)gt;
    out.ve = (uint8_t)ve;
    out.nbg = (uint8_t)nbg;
    memcpy(out.bg, bg, sizeof bg);
    memcpy(out.bmac, bmac, sizeof bmac);
    out.has_bmac = has_bmac;
    memcpy(out.gmac, gmac, sizeof gmac);
    out.has_gmac = has_gmac;
    memcpy(out.grp, grp, sizeof grp);
    err[0] = 0;
    return true;
  }
  return false;
}
