#ifndef AOA_CONTROLLER_SCRIPT_H
#define AOA_CONTROLLER_SCRIPT_H
// controller_script.h -- the XSI twin of examples/aoa_detect/controller_script.py (`ControllerScript`),
// the capture gates' controller stand-in.  It is what the pysim CaptureBench's controller is, one
// notification at a time: take the next notification (always ready: every one is recorded with its
// cycle, as an AxisSlave records), wait `delay` cycles, then send that notification's answer -- a
// StateMsg from `in_bundle`, by `answer_index` (-1: no answer) -- and go on to the next.  As the
// bench's controller writes into a link 64 deep, the answers sent wait in this model's own queue, each
// presented until the capture takes it.  A scripted driver cannot do this: its gaps count from each
// word's taking, and the capture takes an answer only at a block's end.
#include <algorithm>
#include <string>
#include <vector>

#include "xsi_bfm.h"

namespace wfbfm {

class AoaControllerScript : public XsiSimObj {
public:
    AoaControllerScript(Dut& d, const std::string& notif, Dut& d2, const std::string& state,
                        int k_in = 2, int k_out = 2)
        : d_(d), k_in_(k_in < 1 ? 1 : k_in), k_out_(k_out < 1 ? 1 : k_out), data_(k_in_, 0),
          xz_(k_in_, 0), name_(notif) {
        (void)d2;                                   // one Dut: both prefixes are its ports
        N_data  = d.port((notif + "_TDATA").c_str());
        N_valid = d.port((notif + "_TVALID").c_str());
        N_ready = d.port((notif + "_TREADY").c_str());
        N_last  = d.port_opt((notif + "_TLAST").c_str());
        S_data  = d.port((state + "_TDATA").c_str());
        S_valid = d.port((state + "_TVALID").c_str());
        S_ready = d.port((state + "_TREADY").c_str());
        S_last  = d.port_opt((state + "_TLAST").c_str());
        S_keep  = d.port_opt((state + "_TKEEP").c_str());
        S_strb  = d.port_opt((state + "_TSTRB").c_str());
    }

    //: The answers, one burst (one StateMsg) each, read in pre_sim.
    std::string in_bundle;
    //: Per notification, in the order they come: the burst of its answer, or -1 for none.
    std::vector<int> answer_index;
    //: Cycles from taking a notification (after the previous answer was taken) to its answer.
    int delay = 0;
    //: The notifications, with their cycles, as an AxisSlave dumps them.
    std::string out_bundle;

    void pre_sim() override {
        if (!in_bundle.empty()) {
            const int kb = BurstBundle::read_chunks(in_bundle);
            if (kb != k_out_) {
                std::fprintf(stderr, "FATAL: %s holds %d-chunk words; the answers port takes %d\n",
                             in_bundle.c_str(), kb, k_out_);
                std::exit(5);
            }
            answers_ = BurstBundle::read_words(in_bundle);
        }
    }

    void sample() override {
        n_valid_ = d_.get1(N_valid, &n_valid_xz_);
        d_.getChunks(N_data, data_.data(), k_in_, xz_.data());
        n_last_ = (N_last >= 0) ? d_.get1(N_last) : 0u;
        n_beat_ = n_valid_ != 0;                     // always ready
        s_beat_ = presenting_ && d_.get1(S_ready) != 0u;
    }

    void update() override {
        ++cycle_;                                    // 1-based, the count an AxisSlave keeps
        if (n_beat_) {
            for (int i = 0; i < k_in_; ++i)
                if (xz_[i]) Dut::fatal_xz(name_ + "_TDATA", cycle_, (long)taken_.size(), i, xz_[i], n_valid_xz_);
            words_.insert(words_.end(), data_.begin(), data_.end());
            taken_.push_back(cycle_);
            if (N_last >= 0 && n_last_) bounds_.push_back((uint64_t)(words_.size() / k_in_));
        }
        if (s_beat_) outq_.erase(outq_.begin());     // the front answer taken
        // The controller, one notification at a time: its answer `delay` cycles after both its
        // taking and the previous answer's sending.
        while (next_ < (int)taken_.size()) {
            if (due_ < 0) due_ = std::max(taken_[next_], free_from_) + delay;
            if (cycle_ < due_) break;
            const int a = next_ < (int)answer_index.size() ? answer_index[next_] : -1;
            if (a >= 0) outq_.push_back(a);
            free_from_ = cycle_;
            ++next_;
            due_ = -1;
        }
        presenting_ = !outq_.empty();
        if (presenting_) {
            const int a = outq_.front();
            word_.assign(answers_.begin() + (size_t)a * k_out_, answers_.begin() + (size_t)(a + 1) * k_out_);
        }
    }

    void drive() override {
        d_.put1(N_ready, 1u);
        std::vector<uint64_t> z(k_out_, 0);
        d_.putChunks(S_data, presenting_ ? word_.data() : z.data(), k_out_);
        d_.put1(S_valid, presenting_ ? 1u : 0u);
        if (S_last >= 0) d_.put1(S_last, 1u);
        if (S_keep >= 0 || S_strb >= 0) {
            std::vector<uint64_t> ones(k_out_, ~(uint64_t)0);
            if (S_keep >= 0) d_.putChunks(S_keep, ones.data(), k_out_);
            if (S_strb >= 0) d_.putChunks(S_strb, ones.data(), k_out_);
        }
    }

    void post_sim() override {
        if (out_bundle.empty()) return;
        std::vector<uint64_t> b = bounds_;
        const uint64_t n = (uint64_t)(words_.size() / k_in_);
        if (b.empty() || b.back() != n) b.push_back(n);
        BurstBundle::write_capture(out_bundle, words_, taken_, b, k_in_);
    }

    bool done() const { return next_ >= (int)answer_index.size() && outq_.empty(); }

private:
    Dut& d_;
    int k_in_, k_out_;
    int N_data = -1, N_valid = -1, N_ready = -1, N_last = -1;
    int S_data = -1, S_valid = -1, S_ready = -1, S_last = -1, S_keep = -1, S_strb = -1;
    std::vector<uint64_t> data_, xz_;
    uint32_t n_valid_ = 0, n_last_ = 0;
    bool n_valid_xz_ = false;
    bool n_beat_ = false, s_beat_ = false, presenting_ = false;
    long cycle_ = 0, free_from_ = 0, due_ = -1;
    int next_ = 0;
    std::vector<long> taken_;
    std::vector<int> outq_;
    std::vector<uint64_t> words_, bounds_, answers_, word_;
    std::string name_;
};

}  // namespace wfbfm

#endif  // AOA_CONTROLLER_SCRIPT_H
