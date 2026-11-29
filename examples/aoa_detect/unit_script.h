#ifndef AOA_UNIT_SCRIPT_H
#define AOA_UNIT_SCRIPT_H
// unit_script.h -- the XSI twin of examples/aoa_detect/unit_script.py (`UnitScript`), the controller
// gates' stand-in for a unit (plans/aoa_devices_rtl.md, Part C): its jobs taken as they come (each
// recorded with its cycle, as an AxisSlave records), each checked against the script's job -- a job not
// the script's is a fatal error, the pool dispatching otherwise than pysim did -- and answered in turn,
// `delays[k]` cycles after both its taking and the previous result's sending, with the script's result
// (`in_bundle`, one burst each), presented until taken.
#include <algorithm>
#include <cstdio>
#include <cstdlib>
#include <string>
#include <vector>

#include "xsi_bfm.h"

namespace wfbfm {

class AoaUnitScript : public XsiSimObj {
public:
    AoaUnitScript(Dut& d, const std::string& job, Dut& d2, const std::string& res, int k = 2)
        : d_(d), k_(k < 1 ? 1 : k), data_(k_, 0), xz_(k_, 0), name_(job) {
        (void)d2;                                   // one Dut: both prefixes are its ports
        J_data  = d.port((job + "_TDATA").c_str());
        J_valid = d.port((job + "_TVALID").c_str());
        J_ready = d.port((job + "_TREADY").c_str());
        R_data  = d.port((res + "_TDATA").c_str());
        R_valid = d.port((res + "_TVALID").c_str());
        R_ready = d.port((res + "_TREADY").c_str());
        R_last  = d.port_opt((res + "_TLAST").c_str());
        R_keep  = d.port_opt((res + "_TKEEP").c_str());
        R_strb  = d.port_opt((res + "_TSTRB").c_str());
    }

    //: The results, one burst (one word) each, in the order the jobs come.
    std::string in_bundle;
    //: The jobs the script expects, one burst each, in order (empty: not checked).
    std::string expect_bundle;
    //: Per job: cycles from its taking (and the previous result's sending) to its result.
    std::vector<int> delays;
    //: The jobs taken, with their cycles, as an AxisSlave dumps them.
    std::string out_bundle;
    //: The results as the DUT took them, with their cycles (empty: not dumped).
    std::string sent_bundle;

    void pre_sim() override {
        results_ = load(in_bundle);
        expect_ = load(expect_bundle);
    }

    void sample() override {
        j_valid_ = d_.get1(J_valid, &j_valid_xz_);
        d_.getChunks(J_data, data_.data(), k_, xz_.data());
        j_beat_ = j_valid_ != 0;                     // always ready
        r_beat_ = presenting_ && d_.get1(R_ready) != 0u;
    }

    void update() override {
        ++cycle_;                                    // 1-based, the count an AxisSlave keeps
        if (j_beat_) {
            const size_t n = taken_.size();
            for (int i = 0; i < k_; ++i)
                if (xz_[i]) Dut::fatal_xz(name_ + "_TDATA", cycle_, (long)n, i, xz_[i], j_valid_xz_);
            if (!expect_.empty()) {
                if ((n + 1) * k_ > expect_.size() ||
                    !std::equal(data_.begin(), data_.end(), expect_.begin() + n * k_)) {
                    std::fprintf(stderr, "FATAL: %s: job %zu at cycle %ld is not the script's\n",
                                 name_.c_str(), n, cycle_);
                    std::exit(6);
                }
            }
            words_.insert(words_.end(), data_.begin(), data_.end());
            taken_.push_back(cycle_);
        }
        if (r_beat_) {
            sent_words_.insert(sent_words_.end(), word_.begin(), word_.end());
            sent_.push_back(cycle_);
            outq_.erase(outq_.begin());
        }
        while (next_ < (int)taken_.size()) {
            const int dl = next_ < (int)delays.size() ? delays[next_] : 0;
            if (due_ < 0) due_ = std::max(taken_[next_], free_from_) + dl;
            if (cycle_ < due_) break;
            if ((size_t)(next_ + 1) * k_ > results_.size()) {
                std::fprintf(stderr, "FATAL: %s: job %d has no scripted result\n", name_.c_str(), next_);
                std::exit(6);
            }
            outq_.push_back(next_);
            free_from_ = cycle_;
            ++next_;
            due_ = -1;
        }
        presenting_ = !outq_.empty();
        if (presenting_) {
            const int a = outq_.front();
            word_.assign(results_.begin() + (size_t)a * k_, results_.begin() + (size_t)(a + 1) * k_);
        }
    }

    void drive() override {
        d_.put1(J_ready, 1u);
        std::vector<uint64_t> z(k_, 0);
        d_.putChunks(R_data, presenting_ ? word_.data() : z.data(), k_);
        d_.put1(R_valid, presenting_ ? 1u : 0u);
        if (R_last >= 0) d_.put1(R_last, 1u);
        if (R_keep >= 0 || R_strb >= 0) {
            std::vector<uint64_t> ones(k_, ~(uint64_t)0);
            if (R_keep >= 0) d_.putChunks(R_keep, ones.data(), k_);
            if (R_strb >= 0) d_.putChunks(R_strb, ones.data(), k_);
        }
    }

    void post_sim() override {
        if (!out_bundle.empty()) {
            std::vector<uint64_t> b;
            for (size_t i = 1; i <= taken_.size(); ++i) b.push_back((uint64_t)i);   // a word a job
            BurstBundle::write_capture(out_bundle, words_, taken_, b, k_);
        }
        if (!sent_bundle.empty()) {
            std::vector<uint64_t> b;
            for (size_t i = 1; i <= sent_.size(); ++i) b.push_back((uint64_t)i);
            BurstBundle::write_capture(sent_bundle, sent_words_, sent_, b, k_);
        }
    }

private:
    std::vector<uint64_t> load(const std::string& dir) {
        if (dir.empty()) return {};
        const int kb = BurstBundle::read_chunks(dir);
        if (kb != k_) {
            std::fprintf(stderr, "FATAL: %s holds %d-chunk words; the port takes %d\n", dir.c_str(), kb, k_);
            std::exit(5);
        }
        return BurstBundle::read_words(dir);
    }

    Dut& d_;
    int k_;
    int J_data = -1, J_valid = -1, J_ready = -1;
    int R_data = -1, R_valid = -1, R_ready = -1, R_last = -1, R_keep = -1, R_strb = -1;
    std::vector<uint64_t> data_, xz_;
    uint32_t j_valid_ = 0;
    bool j_valid_xz_ = false;
    bool j_beat_ = false, r_beat_ = false, presenting_ = false;
    long cycle_ = 0, free_from_ = 0, due_ = -1;
    int next_ = 0;
    std::vector<long> taken_, sent_;
    std::vector<int> outq_;
    std::vector<uint64_t> words_, results_, expect_, word_, sent_words_;
    std::string name_;
};

}  // namespace wfbfm

#endif  // AOA_UNIT_SCRIPT_H
