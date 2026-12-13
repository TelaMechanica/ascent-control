// Offline performance study. Coordinates refer to the approved 1774 x 887 key.
// Draw jointed digits and eyelids above the stationary costume and planted wrist.
#include <cairo/cairo.h>
#include <algorithm>
#include <array>
#include <cmath>
#include <cstdio>
#include <cstdlib>
using namespace std;
struct Point {
    double x,y;
    Point operator+(Point p)const{return {x+p.x,y+p.y};}
    Point operator-(Point p)const{return {x-p.x,y-p.y};}
    Point scale(double s)const{return {x*s,y*s};}
    Point turn(double a)const{return {x*cos(a)-y*sin(a),x*sin(a)+y*cos(a)};}
};
using Chain=array<Point,4>;
static const Chain rest[]={
    {{{460,769},{422,781},{401,800},{385,814}}},
    {{{472,773},{433,784},{410,805},{395,817}}},
    {{{484,783},{448,792},{427,808},{414,818}}},
    {{{497,796},{474,801},{460,810},{445,819}}}
};
double ease(double x){x=clamp(x,0.,1.);return x*x*(3-2*x);}
double pulse(double t,double a,double b,double c,double d){
    return ease((t-a)/(b-a))*ease((d-t)/(d-c));
}
void color(cairo_t *c,unsigned v,double alpha=1){
    cairo_set_source_rgba(c,(v>>16)/255.,((v>>8)&255)/255.,(v&255)/255.,alpha);
}
void move(cairo_t*c,Point p){cairo_move_to(c,p.x,p.y);}
void line(cairo_t*c,Point p){cairo_line_to(c,p.x,p.y);}
void digit(cairo_t *c,int i,double lift){
    const auto &base=rest[i];
    Chain p=base;
    // Extension at the knuckle and a smaller, curl toward the nail.
    for(int j=1;j<4;++j){
        const double angle=j==1?.58:j==2?.78:.49;
        p[j]=p[j-1]+(base[j]-base[j-1]).turn(angle*lift);
    }
    double width[]={6.4,8.1,8.6,6.4};
    for(int k=0;k<3;++k){
        double r=width[i]+(k==0?1.7:k==1?0:-2.5);
        move(c,p[0]); for(int j=1;j<4;++j)line(c,p[j]);
        cairo_set_line_width(c,2*r);
        if(k==0)color(c,0x240910);
        if(k==1)color(c,0x934b40);
        auto g=cairo_pattern_create_linear(p[1].x-2,p[1].y-10,p[1].x+2,p[1].y+10);
        if(k==2){
            cairo_pattern_add_color_stop_rgb(g,0,1,.81,.73);
            cairo_pattern_add_color_stop_rgb(g,.57,.94,.66,.56);
            cairo_pattern_add_color_stop_rgb(g,1,.72,.37,.32);
            cairo_set_source(c,g);
        }
        cairo_stroke(c);
        cairo_pattern_destroy(g);
    }
    auto tip=p[3];
    cairo_save(c); cairo_translate(c,tip.x,tip.y);
    cairo_rotate(c,atan2(tip.y-p[2].y,tip.x-p[2].x));
    cairo_move_to(c,-4,0);cairo_curve_to(c,-4,-6,6,-4,15,0);
    cairo_curve_to(c,6,4,-4,6,-4,0);
    color(c,0xab0c29);cairo_fill_preserve(c);color(c,0x3b0013);
    cairo_set_line_width(c,1.4);cairo_stroke(c);
    cairo_move_to(c,-1,2); cairo_line_to(c,7,1);color(c,0xff8194);cairo_stroke(c);
    cairo_restore(c);
}
void fingers(cairo_t*c,double t){
    double lift[4],maximum=0;
    for(int i=0;i<4;++i){
        double delay=i*.072;
        lift[i]=.69*pulse(t,.55+delay,.99+delay,1.06+delay,1.29+delay)
            +.55*pulse(t,1.97+delay,2.26+delay,2.29+delay,2.47+delay)
            +(i==0?.98:i==1?.80:i==2?.41:.16)*pulse(t,3.04,3.62,3.72,4.02)
            +(i==0?.71:i==1?.53:i==2?.23:.05)*pulse(t,4.10,4.41,4.44,4.66);
        maximum=max(maximum,lift[i]);
    }
    if(maximum<=0)return;
    cairo_push_group(c);
    color(c,0);
    cairo_move_to(c,320,834);cairo_line_to(c,320,755);cairo_line_to(c,467,755);
    cairo_line_to(c,467,761);cairo_curve_to(c,483,767,516,794,501,809);
    cairo_line_to(c,501,840); cairo_close_path(c);cairo_fill(c);
    // The metacarpals remain connected to the planted heel of the palm.
    color(c,0x994e44);
    cairo_move_to(c,449,779);cairo_line_to(c,465,763);
    cairo_curve_to(c,485,769,501,788,501,801);
    cairo_line_to(c,475,805);cairo_close_path(c);cairo_fill(c);
    for(int i=0;i<4;++i)digit(c,i,lift[i]);
    cairo_pop_group_to_source(c);cairo_paint_with_alpha(c,ease(maximum/.28));
}
void lid(cairo_t*c,double closed,bool far){
    if(closed<=0)return;
    cairo_save(c);
    cairo_translate(c,far?447:377,far?310:303);
    cairo_scale(c,far?-.73:1,far?.84:1);
    cairo_rotate(c,.16);
    cairo_push_group(c);
    auto g=cairo_pattern_create_linear(0,-12,0,15);
    cairo_pattern_add_color_stop_rgb(g,0,.39,.15,.14);
    cairo_pattern_add_color_stop_rgb(g,.58,.82,.46,.36);
    cairo_pattern_add_color_stop_rgb(g,1,.98,.73,.61);
    cairo_set_source(c,g);
    cairo_move_to(c,-27,-8);cairo_curve_to(c,-15,-19,19,-11,26,8);
    cairo_curve_to(c,6,19,-20,18,-27,-8);cairo_fill(c);cairo_pattern_destroy(g);
    color(c,0x180910);
    cairo_move_to(c,-32,-5);cairo_curve_to(c,-18,5,6,11,25,6);
    cairo_curve_to(c,5,15,-18,14,-32,-5);cairo_fill(c);
    cairo_pop_group_to_source(c);cairo_paint_with_alpha(c,closed);cairo_restore(c);
}
// Mild balances the jaw on the supporting palm. The collar stays on the
// rib cage. Forelocks trail the head and fall back under gravity.
static void headPath(cairo_t*c){
    cairo_move_to(c,175,60);cairo_line_to(c,520,60);cairo_line_to(c,520,300);
    cairo_line_to(c,496,331);cairo_line_to(c,458,351);
    cairo_curve_to(c,452,365,437,397,422,417);
    cairo_curve_to(c,400,430,365,401,343,388);
    cairo_line_to(c,321,356);cairo_line_to(c,287,340);
    cairo_line_to(c,175,301);cairo_close_path(c);
}
static void head(cairo_t*c,cairo_surface_t *key,double t,double blink,double wink){
    double a=-.187*pulse(t,.50,1.34,1.61,2.42)
             -.077*pulse(t,2.34,2.70,2.75,3.03)
             -.214*pulse(t,3.05,3.69,3.91,4.74)
             -.023*pulse(t,4.71,4.84,4.86,5.06);
    if(a==0){lid(c,blink+wink,false);lid(c,blink,true);return;}
    cairo_save(c);
    cairo_push_group(c);
    color(c,0); headPath(c); cairo_fill(c);
    // Neck and shadow behind the lifting jaw.
    color(c,0x80473b);
    cairo_move_to(c,341,331);cairo_line_to(c,433,343);
    cairo_line_to(c,416,410);cairo_curve_to(c,390,426,361,416,345,417);
    cairo_close_path(c);cairo_fill(c);
    color(c,0x54261e);cairo_move_to(c,345,373);
    cairo_line_to(c,422,377);cairo_line_to(c,417,408);cairo_close_path(c);cairo_fill(c);
    cairo_save(c);
    cairo_translate(c,315,351);cairo_rotate(c,a);cairo_translate(c,-315,-351);
    headPath(c);cairo_clip(c);
    cairo_set_source_surface(c,key,0,0);cairo_paint(c);
    lid(c,blink+wink,false);lid(c,blink,true);cairo_restore(c);
    for(int i=0;i<2;++i){
        Point anchor=i?Point{481,333}:Point{335,337};
        Point pivot{315,351};
        Point top=pivot+(anchor-pivot).turn(a);
        double end=i?471:348;
        for(int k=0;k<3;++k){
            move(c,top);
            cairo_curve_to(c,top.x+2,382,end+(i?8:-6)+a*24,420,end,452);
            cairo_set_line_width(c,k==0?12:k==1?8:3);
            color(c,k==0?0x130709:k==1?0x430f1d:0x961e37);
            cairo_stroke(c);
        }
    }
    cairo_pop_group_to_source(c);cairo_paint_with_alpha(c,ease(-a/.033));
    cairo_restore(c);
}
int main(int argc,char **argv){
    if(argc!=2 && argc!=3)return 1;
    const bool mild=argc==3;
    auto key=cairo_image_surface_create_from_png(argv[1]);
    if(cairo_image_surface_get_width(key)!=1774||cairo_image_surface_get_height(key)!=887)return 2;
    auto out=cairo_image_surface_create(CAIRO_FORMAT_RGB24,1774,887);
    auto c=cairo_create(out);
    cairo_set_line_cap(c,CAIRO_LINE_CAP_ROUND);cairo_set_line_join(c,CAIRO_LINE_JOIN_ROUND);
    for(int f=0;f<140;++f){
        double t=f/25.;
        cairo_set_source_surface(c,key,0,0); cairo_paint(c);
        fingers(c,t);
        double blink=pulse(t,1.70,1.78,1.82,1.94);
        double wink=pulse(t,3.17,3.32,3.55,3.73);
        if(mild) head(c,key,t,blink,wink);
        else {lid(c,blink+wink,false);lid(c,blink,true);}
        cairo_surface_flush(out);
        if(fwrite(cairo_image_surface_get_data(out),cairo_image_surface_get_stride(out),887,stdout)!=887)return 3;
    }
    cairo_destroy(c);cairo_surface_destroy(out);cairo_surface_destroy(key);
}
