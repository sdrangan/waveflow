// pipe_master.h -- S0b L2 (plans/toy_shared_memory.md): an AXI4 master that requests ahead.
//
// wfbfm::AxiMmMaster has one transaction outstanding at a time: its next address is presented only
// after the last one's B (write) or RLAST (read).  An HLS m_axi reader presents its next address as
// soon as the last one is accepted, so at a crossbar both masters can have a request waiting when
// the slave frees -- the case that tells round robin from request order.  This master does that:
// up to `max_out` transactions in flight per direction, each direction in queue order, W beats
// streamed in AW order with no gap, BREADY / RREADY held high.  Same port names, same cycle
// convention (update() once per cycle after the rising edge) and same ID driving as AxiMmMaster.
#pragma once
#include "xsi_bfm.h"

namespace wfbfm {

class PipeMaster : public XsiSimObj {
public:
    struct Op {
        bool write = false;
        uint64_t addr = 0;
        uint32_t n = 0;
        long not_before = 0;
        long t_req = -1;      ///< cycle the address was first presented
        long t_addr = -1;     ///< cycle of the address handshake
        long t_first = -1;    ///< first data beat
        long t_last = -1;     ///< last data beat (WLAST / RLAST)
        long t_end = -1;      ///< B (write) or RLAST (read)
        uint32_t beats = 0;
        bool done() const { return t_end >= 0; }
    };

    PipeMaster(Dut& d, const std::string& prefix, int bytes_per_word, uint32_t id, int max_out)
        : d_(d), bpw_(bytes_per_word), id_(id), max_out_(max_out) {
        size_ = 0; while ((1 << size_) < bpw_) ++size_;
        auto P = [&](const char* s) { return d.port((prefix + s).c_str()); };
        auto O = [&](const char* s) { return d.port_opt((prefix + s).c_str()); };
        P_awaddr = P("_AWADDR"); P_awlen = P("_AWLEN"); P_awvalid = P("_AWVALID"); P_awready = P("_AWREADY");
        P_wdata = P("_WDATA"); P_wlast = P("_WLAST"); P_wvalid = P("_WVALID"); P_wready = P("_WREADY");
        P_bvalid = P("_BVALID"); P_bready = P("_BREADY");
        P_araddr = P("_ARADDR"); P_arlen = P("_ARLEN"); P_arvalid = P("_ARVALID"); P_arready = P("_ARREADY");
        P_rdata = P("_RDATA"); P_rlast = P("_RLAST"); P_rvalid = P("_RVALID"); P_rready = P("_RREADY");
        P_wstrb = O("_WSTRB");
        P_awid = O("_AWID"); P_arid = O("_ARID");
        P_awsize = O("_AWSIZE"); P_arsize = O("_ARSIZE"); P_awburst = O("_AWBURST"); P_arburst = O("_ARBURST");
        P_awcache = O("_AWCACHE"); P_arcache = O("_ARCACHE");
        const char* zero[] = {"_AWLOCK", "_AWPROT", "_AWQOS", "_AWREGION", "_ARLOCK", "_ARPROT",
                              "_ARQOS", "_ARREGION", "_AWUSER", "_ARUSER", "_WUSER"};
        for (const char* z : zero) { int p = O(z); if (p >= 0) zero_.push_back(p); }
    }

    size_t write(uint64_t addr, uint32_t n, long not_before = 0) {
        Op o; o.write = true; o.addr = addr; o.n = n; o.not_before = not_before;
        w_.push_back(o); return w_.size() - 1;
    }
    size_t read(uint64_t addr, uint32_t n, long not_before = 0) {
        Op o; o.write = false; o.addr = addr; o.n = n; o.not_before = not_before;
        r_.push_back(o); return r_.size() - 1;
    }
    const std::vector<Op>& writes() const { return w_; }
    const std::vector<Op>& reads() const { return r_; }
    bool idle() const { return bi_ >= w_.size() && ri_ >= r_.size(); }

    void sample() override {
        awready_ = d_.get1(P_awready); wready_ = d_.get1(P_wready); bvalid_ = d_.get1(P_bvalid);
        arready_ = d_.get1(P_arready); rvalid_ = d_.get1(P_rvalid); rlast_ = d_.get1(P_rlast);
        aw_beat_ = h_awvalid_ && awready_;
        w_beat_  = h_wvalid_ && wready_;
        b_beat_  = bvalid_;
        ar_beat_ = h_arvalid_ && arready_;
        r_beat_  = rvalid_;
    }

    void update() override {
        ++cycle_;
        if (aw_beat_) { w_[awi_].t_addr = cycle_; ++awi_; h_awvalid_ = 0; }
        if (w_beat_) {
            Op& o = w_[wi_];
            if (o.t_first < 0) o.t_first = cycle_;
            if (++o.beats >= o.n) { o.t_last = cycle_; ++wi_; }
        }
        if (b_beat_) { if (bi_ < w_.size()) w_[bi_++].t_end = cycle_; }
        if (ar_beat_) { r_[ari_].t_addr = cycle_; ++ari_; h_arvalid_ = 0; }
        if (r_beat_ && ri_ < r_.size()) {
            Op& o = r_[ri_];
            if (o.t_first < 0) o.t_first = cycle_;
            ++o.beats;
            if (rlast_) { o.t_last = o.t_end = cycle_; ++ri_; }
        }
        if (!h_awvalid_ && awi_ < w_.size() && cycle_ >= w_[awi_].not_before
            && (long)(awi_ - bi_) < max_out_) {
            h_awvalid_ = 1; w_[awi_].t_req = cycle_ + 1;
        }
        // W beats for any write whose address has been presented (AXI allows W with or after AW).
        h_wvalid_ = (wi_ < w_.size()) && (wi_ < awi_ || (wi_ == awi_ && h_awvalid_)) ? 1 : 0;
        if (!h_arvalid_ && ari_ < r_.size() && cycle_ >= r_[ari_].not_before
            && (long)(ari_ - ri_) < max_out_) {
            h_arvalid_ = 1; r_[ari_].t_req = cycle_ + 1;
        }
    }

    void drive() override {
        const Op* aw = (h_awvalid_ && awi_ < w_.size()) ? &w_[awi_] : nullptr;
        const Op* wo = (h_wvalid_ && wi_ < w_.size()) ? &w_[wi_] : nullptr;
        const Op* ar = (h_arvalid_ && ari_ < r_.size()) ? &r_[ari_] : nullptr;
        d_.putW(P_awaddr, aw ? aw->addr : 0);
        d_.putW(P_awlen, aw ? aw->n - 1 : 0);
        d_.put1(P_awvalid, h_awvalid_);
        d_.putW(P_wdata, wo ? (wo->addr << 8) + wo->beats : 0);
        d_.put1(P_wlast, (wo && wo->beats + 1 == wo->n) ? 1u : 0u);
        d_.put1(P_wvalid, h_wvalid_);
        const uint64_t strb_all = (bpw_ >= 64) ? ~(uint64_t)0 : ((1ull << bpw_) - 1);
        if (P_wstrb >= 0) d_.putW(P_wstrb, strb_all);
        d_.put1(P_bready, 1);
        d_.putW(P_araddr, ar ? ar->addr : 0);
        d_.putW(P_arlen, ar ? ar->n - 1 : 0);
        d_.put1(P_arvalid, h_arvalid_);
        d_.put1(P_rready, 1);
        if (P_awid >= 0) d_.putW(P_awid, id_);
        if (P_arid >= 0) d_.putW(P_arid, id_);
        if (P_awsize >= 0) d_.putW(P_awsize, size_);
        if (P_arsize >= 0) d_.putW(P_arsize, size_);
        if (P_awburst >= 0) d_.putW(P_awburst, 1);
        if (P_arburst >= 0) d_.putW(P_arburst, 1);
        if (P_awcache >= 0) d_.putW(P_awcache, 3);
        if (P_arcache >= 0) d_.putW(P_arcache, 3);
        for (int p : zero_) d_.putW(p, 0);
    }

private:
    Dut& d_;
    int bpw_, size_;
    uint32_t id_;
    long max_out_;
    std::vector<Op> w_, r_;
    size_t awi_ = 0, wi_ = 0, bi_ = 0, ari_ = 0, ri_ = 0;
    long cycle_ = 0;
    int P_awaddr, P_awlen, P_awvalid, P_awready, P_wdata, P_wlast, P_wvalid, P_wready, P_bvalid,
        P_bready, P_araddr, P_arlen, P_arvalid, P_arready, P_rdata, P_rlast, P_rvalid, P_rready,
        P_wstrb, P_awid, P_arid, P_awsize, P_arsize, P_awburst, P_arburst, P_awcache, P_arcache;
    std::vector<int> zero_;
    uint32_t h_awvalid_ = 0, h_wvalid_ = 0, h_arvalid_ = 0;
    uint32_t awready_ = 0, wready_ = 0, bvalid_ = 0, arready_ = 0, rvalid_ = 0, rlast_ = 0;
    bool aw_beat_ = false, w_beat_ = false, b_beat_ = false, ar_beat_ = false, r_beat_ = false;
};

}  // namespace wfbfm
